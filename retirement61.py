"""Reconcile stale monitor cursors. This module has no Docker or file access."""
import re

TEST = re.compile(r"(books-audio-test-[0-9a-f]{6,40})/(books-audio|restore-check|init)")
ONCE = re.compile(r"(?:books-audio-nachholen[0-9]+-[0-9]{8}(?:-follow|-jelly)?|readarr-[0-9]+-review)\.service")
KEEP = 90 * 86400


class Reconcile:
    """A missing row is not a removal certificate. Require two fresh samples.

    An old read-only observer has no Compose catalogue or creation dates.
    For those hosts reviewed exceptions are bound to one exact container ID.
    No name masks a later deployment or a real service failure.
    """

    def __init__(self, scan, data):
        self.scan = scan
        self.now = scan.stamp
        self.active = scan.cleanup and not scan.include
        self.complete = (self.active and data.get("verified") is True
                         and not any(data.get(k) for k in ("gap", "errors", "pending"))
                         and self.now > scan.old.get("since", 0))
        self.old = scan.old.get("retired61", {})
        self.retired = {}
        self.review = dict(scan.old.get("review61", {}))
        self.candidates = {}

    def confirmed(self, name, key):
        previous = self.scan.old.get("candidates61", {}).get(name)
        if previous == key and self.scan.old.get("verified_at") == self.scan.old.get("since"):
            return True
        self.candidates[name] = key
        return False

    def keep(self, name, reason, mode, old):
        previous = self.old.get(name, {})
        at = previous.get("at", self.now)
        if mode == "created" or self.now - at <= KEEP:
            self.retired[name] = dict(name=name, at=at, reason=reason, mode=mode, row=old)

    def finish(self):
        if self.review:
            self.scan.new["review61"] = self.review
        if self.candidates:
            self.scan.new["candidates61"] = self.candidates
        if self.retired:
            self.scan.new["retired61"] = self.retired
        self.scan.details["retired61"] = [
            {k: record[k] for k in ("name", "at", "reason")}
            for record in sorted(self.retired.values(), key=lambda r: r["name"])
        ]

    def docker(self, data, prev):
        from dockge62 import Catalogue
        self.catalogue = Catalogue(data, self.now)
        rows, services = data["rows"], data["services"]
        current_targets = {v["target"] for v in rows.values() if v["target"]}
        recent = {event[2] for event in data["events"]}
        observed_ids = {row["id"] for row in rows.values()} | {event[1] for event in data["events"]}
        self.scan.recheck = set(self.old) | set(self.review) | set(self.scan.old.get("candidates61", {}))
        inactive = set()
        for name, record in self.old.items():
            old = record["row"]
            target = old["target"]
            # Reappearance, a new Compose requirement or any event unarchives
            # immediately. Never inherit a stale suppression from another ID.
            if name in recent or name in services.values() or target in services:
                continue
            if record["mode"] == "created" and name in rows:
                if dormant(rows[name], old):
                    if self.active:
                        self.keep(name, record["reason"], "created", old)
                        inactive.add(name)
                    else:
                        self.review[name] = dict(mode="created", id=old["id"], target=target)
                continue
            if name in rows or target in current_targets:
                continue
            if record["mode"] in ("dockge", "gone") and self.catalogue.declared(target):
                prev.setdefault(name, dict(old, down=False, missing=self.now))
                continue
            if record["mode"] == "dockge":
                # Restore monitoring if the declaration comes back *before*
                # its container, or automatic cleanup has been disabled.
                if self.active:
                    self.keep(name, record["reason"], "dockge", old)
                else:
                    prev.setdefault(name, dict(old, down=False, missing=self.now))
                continue
            if self.active and record["mode"] == "gone":
                self.keep(name, record["reason"], "gone", old)
            elif record["mode"] == "gone":
                self.review[name] = dict(mode="gone", id=old["id"], target=target)
                prev.setdefault(name, old)
        for name, old in list(prev.items()):
            ident, target = old.get("id"), old.get("target")
            if not ident or not target or not old.get("persistent"):
                continue
            proof = self.review.get(name)
            row = rows.get(name)
            mode = "created" if row else "gone"
            reviewed = proof == dict(id=ident, target=target, mode=mode)
            if proof and not reviewed:
                self.review.pop(name, None)
            if (name in recent or target in services or name in services.values()
                    or (row and not dormant(row, old))
                    or (not row and (target in current_targets or ident in observed_ids
                                     or self.catalogue.declared(target)))):
                self.review.pop(name, None)
                continue
            test = TEST.fullmatch(target)
            temporary = (test and name == "-".join(test.groups()) + "-1" and not row)
            if (not self.complete or not self.scan.watches(name, target) or old.get("oom")
                    or old.get("fault61") or old.get("seen_error") or old.get("planned") or old.get("expected")):
                continue
            key = [ident, target, mode]
            if not (temporary or reviewed):
                token = None if row else self.catalogue.removal(old)
                if not token:
                    continue
                mode = "dockge"
                key = [ident, target, mode, token]
                if self.now - self.scan.old.get("since", 0) > self.scan.fresh_for:
                    self.candidates[name] = key
                    continue
            if not self.confirmed(name, key):
                continue
            reason = ("Nie gestartete Instanz" if row else
                      "Aus Dockge entfernt" if mode == "dockge" else
                      "Entfernte Testinstanz" if temporary else "Aus dem Stack entfernt")
            self.keep(name, reason, mode, old)
            if row:
                inactive.add(name)
            self.review.pop(name, None)
            del prev[name]
        self.finish()
        return inactive

    def systemd(self, data, previous, daemons):
        units = data["units"]
        for name, record in self.old.items():
            if name in units:
                continue
            if self.active:
                self.keep(name, record["reason"], "unit", record["row"])
            else:
                previous[name] = record["row"]
                daemons.add(name)
        for name, state in list(previous.items()):
            if (self.complete and state in ("running", "stopped") and name not in units
                    and name not in self.scan.old.get("unresolved61", ())
                    and name not in data.get("muted", ()) and self.scan.watches(name)
                    and ONCE.fullmatch(name)):
                if self.confirmed(name, "absent"):
                    self.keep(name, "Beendeter Einmalauftrag", "unit", state)
                    del previous[name]
                    daemons.discard(name)
        self.finish()


def dormant(row, old):
    return (row.get("status") == "created" and row.get("id") == old.get("id")
            and row.get("target") == old.get("target") and row.get("persistent")
            and not row.get("planned") and not row.get("health") and not row.get("oom")
            and row.get("exit") == row.get("restarts") == old.get("count") == 0)


def reviewed(kind, cursor, evidence, now):
    """Bind the host administrator's one-time inventory to an existing observation.

    Input is local to the administrator. No web request, host query or service
    command. Importing evidence cannot clear a single alarm on its own.
    """
    def require(ok):
        if not ok:
            raise ValueError("Veralteter oder unvollständiger Bestandsnachweis.")

    require(kind in ("kopia", "docker") and type(evidence) is dict and 0 < len(evidence) <= 200)
    require(0 <= now - cursor.get("since", 0) <= 300)
    out = dict(cursor.get("review61", {}))
    for name, record in evidence.items():
        require(type(record) is dict and type(name) is str)
        if kind == "kopia":
            tokens = cursor.get("extra_tokens", {}).get(name)
            last = cursor.get("latest", {}).get(name)
            require(re.fullmatch("Quelle-[a-f0-9]{12}", name) and type(last) is int and last > 0
                    and name not in cursor.get("expected", ()) and name in cursor.get("issues", ())
                    and tokens and len(tokens) == 2 and record == dict(tokens=tokens, last=last)
                    and now - last >= 14 * 86400)
            out[name] = last
        else:
            row = cursor["containers"].get(name, {})
            mode = record.get("mode")
            require(mode in ("gone", "created") and row.get("down") and not row.get("expected")
                    and not row.get("oom") and not row.get("fault61") and row.get("persistent") and row.get("target")
                    and re.fullmatch("[a-f0-9]{64}", row.get("id", ""))
                    and (bool(row.get("missing")) == (mode == "gone"))
                    and cursor.get("verified_at") == cursor["since"]
                    and record == dict(id=row["id"], target=row["target"], mode=mode))
            out[name] = dict(record)
    return dict(cursor, review61=out)


def record_inventory(ops, samples, *, apply=False):
    """Stage old-observer evidence atomically for a fresh normal monitoring pass."""
    from ntfy35 import active, load
    if type(samples) is not dict or not samples or not set(samples) <= {"docker", "kopia"}:
        raise ValueError("Unbekannte Prüfung.")
    with ops.transaction(apply) as con:
        cfg, _ = load(ops, con)
        for kind, entries in samples.items():
            w, = [w for w in cfg["watches"] if w["kind"] == kind and active(cfg, w)]
            if not w.get("auto_cleanup", True) or w.get("include") or set(w.get("exclude", ())).intersection(entries):
                raise ValueError("Einstellungen der Prüfung haben Vorrang.")
            key = "ntfy35.source." + w["id"]
            new = reviewed(kind, ops.get(key, {}, con), entries, int(ops.clock()))
            if apply:
                ops.put(key, new, con)
    return {k: len(v) for k, v in samples.items()}
