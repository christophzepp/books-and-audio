"""One bounded ARR maintenance window per manager and Berlin media night.

The host owns the existing processing lock, validates the transcodes and supplies
the journalled publisher. No control socket or media mount is needed in the GUI.
"""
from contextlib import ExitStack
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import time
import uuid
from zoneinfo import ZoneInfo

import tdarr_notice39 as notices

MANAGERS = notices.APPS
SOFT = frozenset(("source_changed", "source_changed_before_commit", "source_content_changed_before_commit",
                  "source_currently_open", "source_changed_during_staging", "source_not_single_regular_file",
                  "pool_branch_mismatch", "source_extended_attributes_unsupported"))


def night(stamp):
    return (datetime.fromtimestamp(stamp, ZoneInfo("Europe/Berlin")) - timedelta(hours=12)).date().isoformat()


def publish_status(state, prepared, published, stops):
    """Fixed, non-sensitive telemetry. The recovery journal is separate and durable."""
    doc = dict(state=state, at=int(time.time()), prepared=prepared, published=published,
               stops={k: int(k in stops) for k in sorted(MANAGERS)})
    try:
        with notices._directory(write=True) as folder:
            tmp = "." + uuid.uuid4().hex
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(json.dumps(doc).encode())
                    stream.flush()
                    os.fchmod(stream.fileno(), 0o644)
                os.replace(tmp, "status.json", src_dir_fd=folder, dst_dir_fd=folder)
            finally:
                try:
                    os.unlink(tmp, dir_fd=folder)
                except FileNotFoundError:
                    pass
    except (ValueError, OSError):
        return False
    return True


class Batch:
    """Collect validated NVMe results. Only the current request can consume them."""
    def __init__(self, owner, state, publisher, error, idle, ready, persist, *, engine=None):
        self.owner, self.state, self.pub = owner, Path(state), publisher
        self.error, self.idle, self.ready, self.persist = error, idle, ready, persist
        self.engine = engine if engine is not None else publisher.DockerArr()
        self.date = night(owner.row["started"])
        self.groups = {}
        self.stops = set()
        self.pause_limit = None
        self.bytes = 0

    def path(self, app):
        if app not in MANAGERS:
            raise self.error("unapproved_arr_app")
        return self.state / ("window-" + self.date + "-" + app + ".json")

    def used(self, app):
        return os.path.lexists(self.path(app))

    def status(self, value):
        publish_status(value, sum(map(len, self.groups.values())), self.owner.row["published"], self.stops)

    def cost(self, app, size):
        # The original reserve covers copying and rehashing, plus manager restart.
        speed = self.owner.cfg["measured_input_bytes_per_second"]
        return 2 * (self.bytes + size) / speed + 120 * len(set(self.groups) | {app})

    def add(self, record, output, digest):
        app = record["app"]
        if self.used(app):
            raise self.error("arr_window_used", technical=False)
        if time.time() + self.cost(app, record["size"]) >= self.owner.deadline:
            raise self.error("publication_budget", technical=False)
        if any(record["source"] == old["source"] for group in self.groups.values() for old, _ in group):
            raise self.error("duplicate_source")
        record.update(status="validated", output_sha256=digest)
        self.groups.setdefault(app, []).append((record, output))
        self.bytes += record["size"]
        self.owner.save()
        self.status("collecting")

    def guard(self):
        self.owner.guard()
        if self.pause_limit is not None and time.time() >= self.pause_limit:
            raise self.error("publication_budget", technical=False)

    def _fresh(self):
        self.owner.last_playback = self.owner.last_mounts = self.owner.last_resources = 0
        self.guard()
        self.idle()

    def _reserve(self, app, token, current):
        # O_EXCL plus the host lock prevent retries, manual re-entry and a new
        # request after a crash from ever issuing a second stop this night.
        self._fresh()
        if night(time.time()) != self.date:
            raise self.error("phase_deadline", technical=False)
        try:
            fd = os.open(self.path(app), os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise self.error("arr_window_used", technical=False) from None
        with os.fdopen(fd, "w") as stream:
            json.dump(dict(schema=1, app=app, window=token, request=self.owner.request_id,
                           container=current["id"], at=time.time()), stream)
            stream.flush()
            os.fsync(stream.fileno())
        folder = os.open(self.state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
        self.guard()
        if time.time() + 60 >= self.owner.deadline:
            raise self.error("publication_budget", technical=False)
        self.pause_limit = min(self.owner.deadline - 60, time.time() + 230)
        notices.begin(app, current["id"], current["started"], token, self.owner.deadline)

    def _prepare(self, stack, row, output):
        cfg = self.owner.cfg
        snapshot = row.get("source_snapshot")
        if (not isinstance(snapshot, dict) or snapshot.get("app") != row["app"]
                or snapshot.get("source") != row["source"]):
            raise self.error("source_snapshot_mismatch")
        item = row["item_id"]
        return stack.enter_context(self.pub.prepare(
            row["source_snapshot"], output, expected_output_sha256=row["output_sha256"],
            request_id=item, pool=cfg["pool"], roots=cfg["roots"], branches=cfg["branches"],
            guard=self.guard, journal=lambda entry: self.persist(self.state / "publications" / (item + ".json"), entry)))

    def _wait_ready(self, app, ident, previous_start):
        until = time.monotonic() + min(45, max(0, self.owner.deadline - time.time()))
        while time.monotonic() < until:
            current = self.engine.inspect(app)
            if (current["id"] != ident or not current["running"]
                    or not current["started"] or current["started"] == previous_start):
                break
            if self.ready(app):
                if (self.engine.inspect(app) == current and time.monotonic() < until
                        and time.time() < self.owner.deadline):
                    return current["started"]
                break
            time.sleep(1)
        raise self.error("arr_api_not_ready")

    def _window(self, app, rows, done, rejected):
        token = str(uuid.uuid4())
        if self.used(app):
            raise self.error("arr_window_used", technical=False)
        self._fresh()
        initial = self.engine.inspect(app)
        ident = initial["id"]
        if not initial["running"] or not self.ready(app):
            raise self.error("arr_not_ready", technical=False)
        with ExitStack() as stack:
            commits = []
            for row, output in rows:
                if row.get("app") != app:
                    raise self.error("source_snapshot_mismatch")
                try:
                    commits.append((row, self._prepare(stack, row, output)))
                except self.pub.PublishError as exc:
                    if exc.reason not in SOFT:
                        raise
                    rejected(row, exc.reason)
            if not commits:
                return
            seconds = sum(r["size"] for r, _ in commits) / self.owner.cfg["measured_input_bytes_per_second"]
            if seconds + 120 >= self.owner.deadline - time.time() or seconds + 45 >= 230:
                raise self.error("publication_budget", technical=False)
            if not self.ready(app):
                raise self.error("arr_not_ready", technical=False)

            def stopped():
                self.guard()
                actual = self.engine.inspect(app)
                if actual["id"] != ident or actual["running"] or actual["started"] != initial["started"]:
                    raise self.error("arr_stop_unconfirmed")
                return True

            def before_stop(current):
                if current != initial:
                    raise self.error("arr_instance_changed")
                self._reserve(app, token, current)

            resumed = None
            try:
                with self.pub.paused_arr(app, request_id=token, journal_path=self.state / "arr-recovery" / (token + ".json"),
                                         restart_guard=self.owner.storage_guard, engine=self.engine,
                                         expected_id=ident, before_stop=before_stop):
                    self.stops.add(app)
                    self.status("publishing")
                    for row, commit in commits:
                        self.owner.last_playback = 0
                        self.guard()
                        try:
                            result = commit(stopped)
                        except self.pub.PublishError as exc:
                            if exc.reason not in SOFT:
                                raise
                            rejected(row, exc.reason)
                        else:
                            done(row, result)
            finally:
                marked = self.pause_limit is not None
                self.pause_limit = None
                if marked:
                    try:
                        if app in self.stops:
                            resumed = self._wait_ready(app, ident, initial["started"])
                    finally:
                        notices.finish(app, token, bool(resumed), resumed_started=resumed)

    def flush(self, done, rejected):
        for app, rows in self.groups.items():
            try:
                self._window(app, rows, done, rejected)
            except self.error as exc:
                if exc.technical or exc.reason not in ("arr_not_ready", "arr_window_used", "publication_budget"):
                    raise
                for row, _ in rows:
                    if row["status"] == "validated":
                        rejected(row, exc.reason)
