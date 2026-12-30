"""Client-scoped cleanup. Adapted from Cleanuparr's OrphanedFilesCleanupService,
SabnzbdClient, SabnzbdServiceDC and SabnzbdServiceCB. GPL-3.0, third_party/care/cleanuparr.
One explicit mutation per action, only complete claim sets, opt-in and tested by default.
"""

from pathlib import Path, PurePosixPath
import os, stat, time, re, secrets, json
from fnmatch import fnmatchcase
from contextlib import contextmanager, nullcontext
import care24
import care24_lazy
import care23
import music_clients
from ai22 import _clean
from music_audio import Review, relative, mounted, opened, digest, stamp
from music_lidarr import origin

WRITE = Path("/music-cleanup")
STORE = "care25.clients"
BIN = ".books-audio-review"
LAST_MOVE = STORE + ".last_move."
DEFAULT = dict(
    enabled=False,
    paused=False,
    dry=True,
    link="",
    basic="",
    proxy_header=False,
    schedule=60,
    roots=[],
    exclude=[],
    mapping=[],
    delay=7,
    hold=30,
    orphans=False,
    move=False,
    expire=False,
    failed=False,
    retry=False,
    purge=False,
    blocked=[],
    auto_failed=False,
)
LABELS = dict(
    move="In Prüfungsordner verschoben",
    expire="Geprüfte Altdatei endgültig gelöscht",
    restore="Datei zurückgelegt",
    retry="SABnzbd erneut versucht",
    remove="SABnzbd-Fehler entfernt",
    purge="SABnzbd-Fehler mit Dateien gelöscht",
    blocked="Gesperrte Datei entfernt",
)


def profile(db, name):
    cfg = db.get("clients", {}).get(name)
    if not cfg:
        raise Review("Client wählen")
    scope = digest([name, cfg])
    return cfg, scope, DEFAULT | db.get(STORE + "." + scope, {})


def paused(db, name):
    return bool(
        name and name in db.get("clients", {}) and profile(db, name)[2]["paused"]
    )


def fault(t):
    """Keep local, tracker and remote faults separate. Never trust raw server text as a command."""
    status = str(t.get("state", "")).strip().casefold()
    if t.get("client_fault"):
        return t["client_fault"]
    if status in ("missingfiles", "missing_files", "missing files"):
        return "Dateien fehlen"
    if status in ("error", "failed", "aborted", "faulted", "failure", "broken"):
        return "Client meldet Fehler"
    return ""


def readonly(db, name, url):
    cfg, _, opts = profile(db, name)
    return dict(
        name=name,
        kind=cfg["kind"],
        revision=digest([cfg, opts]),
        options={k: opts[k] for k in DEFAULT},
        auth=bool(opts.get("auth")),
        report=db.get(url + (".test" if opts["dry"] else ".live"), {}).get(
            "report", {}
        ),
    )


def validate(ctx, old, p):
    c = dict(p["options"])
    if set(c) != set(DEFAULT) or any(
        type(c[k]) is not type(v) for k, v in DEFAULT.items()
    ):
        raise Review("Einstellungen unvollständig")
    for key in ("roots", "exclude", "blocked", "mapping"):
        if len(c[key]) > 40 or any(
            type(t) is not str or len(t) > 150 or not t.isprintable() or not t
            for t in c[key]
        ):
            raise Review("Ordner und Muster prüfen")
    aliases25(c)
    for path in c["roots"]:
        if any(t.startswith(".") for t in relative("/" + path, "/").parts):
            raise Review("Verdeckte Ordner nicht zulässig")
    if (
        not 5 <= c["schedule"] <= 10080
        or not 1 <= c["hold"] <= 365
        or not 1 <= c["delay"] <= 365
    ):
        raise Review("Fristen prüfen")
    if c["link"]:
        c["link"] = origin(c["link"])
    if c["basic"]:
        if not re.fullmatch("[a-zA-Z0-9._@+-]{1,128}", c["basic"]):
            raise Review("Benutzername prüfen")
        if p.get("password"):
            pw = p["password"]
            if (
                type(pw) is not str
                or not pw.isascii()
                or not pw.isprintable()
                or len(pw) > 256
            ):
                raise Review("Passwort prüfen")
            c["auth"] = ctx["seal"](pw)
        elif old.get("basic") == c["basic"] and old.get("auth"):
            c["auth"] = old["auth"]
        else:
            raise Review("HTTP-Kennwort angeben")
    if (c["expire"] or c["move"]) and (not c["orphans"] or not c["roots"]):
        raise Review("Prüfordner erforderlich")
    if not c["dry"] and p.get("confirm") is not True:
        raise Review("Echtbetrieb ausdrücklich bestätigen")
    return c


def aliases25(opts):
    """Translate a client prefix to a relative folder, never a free host path."""
    roots = {}
    for spec in opts.get("mapping", []):
        source, sep, target = spec.partition("=>")
        source = source.strip()
        if not sep or source in roots:
            raise Review("Eine eindeutige Pfadzuordnung pro Präfix erforderlich")
        src = relative(source, "/")
        dst = relative("/" + target.strip(), "/")
        if any(part.startswith(".") for part in (*src.parts, *dst.parts)):
            raise Review("Verdeckte Pfade nicht zulässig")
        roots[source] = dst
    return roots


def mapped(path, cfg, opts):
    relative(path, "/")
    mappings = aliases25(opts)
    for key in sorted(mappings, key=len, reverse=True):
        if path == key:
            raise Review("Der Stamm eines Downloadbereichs ist kein einzelner Auftrag")
        if path.startswith(key + "/"):
            return relative("/" + str(mappings[key] / relative(path, key)), "/")
    return relative(path, cfg["prefix"])


def unlinked(path, ctx):
    """A missing file or partial inspection is not evidence that a deletion is safe."""
    import care23_cross

    proof = []
    owners, partial, _ = care23_cross._physical(ctx, {path: [0]}, proof)
    if (
        partial
        or owners
        or not proof
        or any(not row[2] or row[-1] != 1 for row in proof)
    ):
        raise Review(
            "Dateien nicht vollständig geprüft oder mit der Bibliothek verknüpft"
        )
    return digest(sorted(proof))


def paths(db, ctx, skip=None, local=None):
    """Claim parent paths too, never act on truncated lists or missing paths."""
    result = set()
    for name, cfg in db.get("clients", {}).items():
        if not ctx["media_allowed"]():
            raise Review("Medienfenster geschlossen")
        if not cfg.get("prefix"):
            raise Review("Präfix fehlt")
        rows = (
            local
            if local is not None and skip and skip[0] == name
            else music_clients.inspect(cfg, ctx)
        )
        if len(rows) >= 500 and cfg["kind"] in ("qbittorrent", "sabnzbd"):
            raise Review("Liste möglicherweise unvollständig")
        opts = profile(db, name)[2]
        for r in rows:
            if skip and (name, r["id"]) == skip:
                continue
            if skip and skip[1].casefold() == r["id"].casefold():
                raise Review("Auftrag ist in einem weiteren Client aktiv")
            if not r.get("path"):
                raise Review("Aktiver Auftrag ohne Pfad")
            rel = mapped(r["path"], cfg, opts)
            result.add(PurePosixPath(str(rel).casefold()))
    return result


def intersects(path, claims):
    test = PurePosixPath(str(path).casefold())
    return any(x == test or x in test.parents or test in x.parents for x in claims)


def failure(db, ctx, ident):
    import care23_arr
    import care24_seeker

    found = []
    for c in db.get(care24.PROFILES, {}).values():
        if not c["enabled"] or c["dry"]:
            continue
        svc = care24_seeker.Api(c, ctx)
        svc.verify()
        for r in care23_arr._queue(svc.queue):
            if str(r.get("downloadId")).casefold() != ident.casefold():
                continue
            found.append(str(r.get("trackedDownloadState")).casefold())
    return (
        {"failed": "failed", "importfailed": "import"}.get(found[0])
        if len(found) == 1
        else None
    )


def assert_unclaimed(db, ctx, name, item, rows, expected=""):
    import care23_arr
    import care24_seeker

    cfg = db.get("clients", {})[name]
    key = item["id"].casefold()
    path = mapped(item["path"], cfg, profile(db, name)[2])
    if key in care24_lazy.reservations(db, ctx) or intersects(
        path, paths(db, ctx, (name, item["id"]), rows)
    ):
        raise Review("Weitere Nutzung erkannt")
    if db.db.execute(
        "SELECT 1 FROM jobs WHERE lower(json_extract(data,'$.row.downloadId'))=? AND status NOT IN ('verified','rejected','cancelled') LIMIT 1",
        (key,),
    ).fetchone():
        raise Review("Musikimport aktiv")
    matched = 0
    for c in db.get(care24.PROFILES, {}).values():
        if not c["enabled"]:
            continue
        svc = care24_seeker.Api(c, ctx)
        svc.verify()
        for r in care23_arr._queue(svc.queue):
            if str(r.get("downloadId")).casefold() != key:
                continue
            if (
                matched
                or c["dry"]
                or expected not in ("failed", "import")
                or str(r.get("trackedDownloadState")).casefold()
                != ("failed" if expected == "failed" else "importfailed")
            ):
                raise Review("Auftrag in Arr-Warteschlange")
            matched += 1
    if expected in ("failed", "import") and not matched:
        raise Review("Fehler nicht mehr aktiv")
    return path


def aliases():
    import music22

    a, b = mounted(WRITE), mounted(music22.DOWNLOADS)
    if not a.samefile(b):
        raise Review("Schreibpfad ist nicht der bestätigte Download-Eingang")
    return a


@contextmanager
def parent(root, rel):
    if len(rel.parts) == 1:
        fd = os.open(root, os.O_NOFOLLOW | os.O_DIRECTORY | os.O_RDONLY)
        try:
            yield fd
        finally:
            os.close(fd)
    else:
        with opened(root, rel.parent, True) as fd:
            yield fd


def regular(fd, name, expected):
    st = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or stamp(st) != expected:
        raise Review("Datei geändert oder verknüpft")


def walk(ctx, root, base, exclude, limit=3000):
    count = 0

    def visit(folder, level):
        nonlocal count
        if level > 8:
            raise Review("Zu viele Unterordner")
        with opened(root, folder, True) as fd, os.scandir(fd) as entries:
            for entry in entries:
                count += 1
                if count > limit or not ctx["media_allowed"]():
                    raise Review("Prüfbereich verkleinern oder Medienfenster prüfen")
                if entry.name.startswith(".") or entry.name.endswith(
                    (".part", ".!qB", ".!ut", ".tmp")
                ):
                    continue
                path = relative("/" + str(folder / entry.name), "/")
                if any(
                    fnmatchcase(str(path).casefold(), s.casefold())
                    or fnmatchcase(entry.name.casefold(), s.casefold())
                    for s in exclude
                ):
                    continue
                st = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(st.st_mode):
                    yield from visit(path, level + 1)
                elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                    yield path, stamp(st)

    yield from visit(base, 0)


def relocate(fd, name, target, new, expected):
    regular(fd, name, expected)
    os.link(name, new, src_dir_fd=fd, dst_dir_fd=target, follow_symlinks=False)
    before = os.stat(name, dir_fd=fd, follow_symlinks=False)
    after = os.stat(new, dir_fd=target, follow_symlinks=False)
    if (
        not stat.S_ISREG(before.st_mode)
        or before.st_ino != expected[1]
        or before.st_nlink != 2
        or stamp(before)[:4] != expected[:4]
        or stamp(before) != stamp(after)
    ):
        raise Review("Verschiebung prüfen")
    os.unlink(name, dir_fd=fd)
    return stamp(os.stat(new, dir_fd=target, follow_symlinks=False))


def _bin_state(db, scope):
    # Keep the older bin format intact and read both values in one snapshot.
    slot, marker = STORE + ".bin." + scope, LAST_MOVE + scope
    rows = dict(db.db.execute("SELECT k,v FROM meta WHERE k IN (?,?)", (slot, marker)))
    return json.loads(rows.get(slot, "{}")), json.loads(rows.get(marker, '""'))


def orphans(db, ctx, opts, scope, now):
    import music22

    claims = paths(db, ctx)
    root = mounted(music22.DOWNLOADS)
    pending, last_move = _bin_state(db, scope)
    result = {}
    for token, entry in pending.items():
        path = PurePosixPath(entry["path"])
        if intersects(path, claims):
            continue
        if not any(PurePosixPath(r) in path.parents for r in opts["roots"]):
            continue
        if any(
            fnmatchcase(str(path).casefold(), s.casefold())
            or fnmatchcase(path.name.casefold(), s.casefold())
            for s in opts["exclude"]
        ):
            continue
        try:
            with opened(root, PurePosixPath(BIN) / token) as fd:
                if stamp(os.fstat(fd)) != entry["expected"]:
                    continue
        except OSError:
            continue
        yield dict(op="restore", token=token, **entry)
        if opts["expire"] and now - entry["at"] >= opts["hold"] * 86400:
            yield dict(op="expire", token=token, **entry)
    for folder in opts["roots"]:
        for rel, proof in walk(ctx, root, PurePosixPath(folder), opts["exclude"]):
            if now - max(proof[3:5]) / 1e9 < opts["delay"] * 86400 or intersects(
                rel, claims
            ):
                continue
            result[rel] = dict(op="move", path=str(rel), expected=proof, after=last_move)
            if len(result) >= 100:
                break
        if len(result) >= 100:
            break
    yield from result.values()


def apply_file(db, ctx, scope, action, now):
    rel = relative("/" + action["path"], "/")
    expected = action["expected"]
    op = action["op"]
    if not ctx["media_allowed"]():
        raise Review("Medienfenster geschlossen")
    root = aliases()
    if op == "blocked":
        with parent(root, rel) as fd:
            regular(fd, rel.name, expected)
            os.unlink(rel.name, dir_fd=fd)
        return
    if intersects(rel, paths(db, ctx)):
        raise Review("Datei jetzt in Nutzung")
    slot = STORE + ".bin." + scope
    pending, last_move = _bin_state(db, scope)
    if op == "move" and action.get("after") != last_move:
        raise Review("Datei erneut prüfen und bestätigen")
    try:
        os.mkdir(root / BIN, 0o700)
    except FileExistsError:
        pass
    with opened(root, PurePosixPath(BIN), True) as dst, parent(root, rel) as fd:
        if op == "move":
            token = secrets.token_hex(16)
            proof = relocate(fd, rel.name, dst, token, expected)
            pending[token] = dict(expected=proof, path=str(rel), at=now)
            # A fast restore can reproduce the exact same inode and ctime.
            # Retain this identifier even after the last file leaves the bin.
            with (nullcontext() if db.db.in_transaction else db.db):
                if not db.db.in_transaction:
                    db.db.execute("BEGIN IMMEDIATE")
                db.put(LAST_MOVE + scope, token)
                db.put(slot, pending)
        else:
            token = action["token"]
            if token not in pending or not re.fullmatch("[0-9a-f]{32}", token):
                raise Review("Freigabe fehlt")
            if op == "restore":
                relocate(dst, token, fd, rel.name, expected)
            elif op == "expire":
                regular(dst, token, expected)
                os.unlink(token, dir_fd=dst)
            else:
                raise Review("Unbekannter Auftrag")
            del pending[token]
            db.put(slot, pending)


def sab_rows(db, ctx, cfg, opts, session):
    import music22
    import music_blocks32
    locally_blocked = music_blocks32.downloads(db)

    result = session.fetch(
        "/api",
        params=dict(apikey=session.key, mode="history", output="json", limit=500),
    )["history"]["slots"]
    if len(result) > 500:
        raise Review("Historie zu groß")
    prefs = db.get("care.rules", care23.RULES)
    seen = set()
    for row in result:
        key = row["nzo_id"]
        if key in seen:
            raise Review("SABnzbd-ID mehrdeutig")
        seen.add(key)
        if (
            not re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", key)
            or row.get("category") != cfg["category"]
            or not cfg["category"]
        ):
            continue
        if digest(key.casefold()) in locally_blocked or care23.muted(dict(downloadId=key), prefs):
            continue
        label = _clean(row.get("name") or "")[:180]
        item = dict(id=key, path=row.get("storage"), name=label)
        guard = digest(
            [
                key,
                row["status"],
                row.get("completed"),
                row.get("fail_message"),
                row.get("storage"),
            ]
        )
        if row["status"] == "Failed":
            if opts["retry"]:
                yield dict(op="retry", item=item, guard=guard)
            if opts["failed"]:
                yield dict(op="remove", item=item, guard=guard)
            if opts["failed"] and opts["purge"] and item["path"]:
                try:
                    evidence = unlinked(mapped(item["path"], cfg, opts), ctx)
                except (Review, OSError):
                    continue
                yield dict(op="purge", item=item, guard=guard, evidence=evidence)
        elif row["status"] == "Completed" and item["path"] and opts["blocked"]:
            folder = mapped(item["path"], cfg, opts)
            for rel, proof in walk(ctx, mounted(music22.DOWNLOADS), folder, []):
                if any(
                    fnmatchcase(rel.name.casefold(), s.casefold())
                    for s in opts["blocked"]
                ):
                    yield dict(
                        op="blocked",
                        path=str(rel),
                        item=item,
                        guard=guard,
                        expected=proof,
                    )


def issue(session, action):
    p = dict(output="json", apikey=session.key)
    if action["op"] == "retry":
        p.update(mode="retry", value=action["item"]["id"])
    else:
        p.update(
            mode="history",
            name="delete",
            value=action["item"]["id"],
            archive="0",
            del_files="1" if action["op"] == "purge" else "0",
        )
    response = session.fetch("/api", data=p)
    if response.get("status") is not True:
        raise Review("Bestätigung von SABnzbd fehlt")


def run(db, ctx, name, cfg, scope, opts, op, p, now):
    if (
        opts["paused"]
        or not opts["enabled"]
        or not ctx["media_allowed"]()
        or db.pending()
    ):
        raise Review("Prüfung deaktiviert, Import aktiv oder Zeitfenster geschlossen")
    rev = digest([cfg, opts])
    slot = STORE + "." + scope + (".test" if opts["dry"] else ".live")
    state = db.get(slot, {})
    if state.get("pending"):
        raise Review("Vorherigen Auftrag prüfen und quittieren")
    session = music_clients.Session(cfg, ctx)
    try:

        def collect():
            if opts["orphans"]:
                yield from orphans(db, ctx, opts, scope, now)
            if cfg["kind"] == "sabnzbd":
                yield from sab_rows(db, ctx, cfg, opts, session)

        actions = {}
        report = []
        auto = ""
        for action in collect():
            token = digest([rev, action])
            # A fresh offer must not reset the existing 24-hour automatic cooldown.
            cooldown = token
            if action["op"] == "move":
                cooldown = digest([rev, {k: v for k, v in action.items() if k != "after"}])
            actions[token] = action, cooldown
            label = _clean(action.get("path") or action["item"]["name"])[:240]
            kind = action["op"]
            report.append(dict(label=label, token=token, op=kind, action=LABELS[kind]))
            if not auto and (
                kind == "move"
                and opts["move"]
                or kind == "expire"
                and opts["expire"]
                or kind == "remove"
                and opts["auto_failed"]
            ):
                if now - state.get("done", {}).get(cooldown, 0) > 86400:
                    auto = token
            if len(report) >= 200:
                break
        token = p.get("token") if op == "apply" else auto if op == "auto" else ""
        if op == "apply" and (
            not token
            or token not in actions
            or token not in state.get("offers", [])
            or not 0 <= now - state.get("at", 0) <= 120
            or p.get("confirm") is not True
        ):
            raise Review("Erneut prüfen und bestätigen")
        state.update(
            at=now,
            offers=list(actions) if op == "preview" else [],
            report=dict(rows=report, at=now),
        )
        if token:
            action, cooldown = actions[token]
            kind = action["op"]
            if not opts["dry"]:
                if kind in ("purge", "blocked"):
                    checked = assert_unclaimed(db, ctx, name, action["item"], None)
                    if kind == "purge" and unlinked(checked, ctx) != action["evidence"]:
                        raise Review("Dateien geändert")
                if not ctx["media_allowed"]():
                    raise Review("Medienfenster geschlossen")
                state["pending"] = token
                db.put(slot, state)
                if kind in ("purge", "retry", "remove"):
                    issue(session, action)
                else:
                    apply_file(db, ctx, scope, action, now)
                state.pop("pending", None)
            state["done"] = {
                **{k: v for k, v in state.get("done", {}).items() if now - v < 86400},
                cooldown: now,
            }
            state["report"]["executed"] = LABELS[kind]
            db.put(slot, state)
            desc = dict(
                id=("sabnzbd-" if "item" in action else "orphans-") + scope,
                name=name,
                dry=opts["dry"],
                retention=30,
                events=[kind],
            )
            care24.log(
                db,
                ctx,
                desc,
                now,
                kind,
                ("Test · " if opts["dry"] else "") + LABELS[kind],
                next(r["label"] for r in report if r["token"] == token),
            )
        db.put(slot, state)
        return state["report"]
    finally:
        session.http.close()


def tick(db, ctx, now):
    tasks = []
    for name in db.get("clients", {}):
        cfg, scope, opts = profile(db, name)
        if opts["paused"] or not opts["enabled"]:
            continue
        slot = STORE + "." + scope + (".test" if opts["dry"] else ".live")
        state = db.get(slot, {})
        if (
            not state.get("pending")
            and now - state.get("at", 0) >= opts["schedule"] * 60
        ):
            tasks.append((state.get("at", 0), name, cfg, scope, opts, slot))
    if not tasks:
        return
    _, name, cfg, scope, opts, slot = min(tasks)
    try:
        import care26_jobs
        with care26_jobs.track("DownloadCleaner"):
            run(db, ctx, name, cfg, scope, opts, "auto", {}, now)
    except Exception:
        state = db.get(slot, {})
        if not state.get("failed") and ctx.get("notify"):
            ctx["notify"](
                slot, name + " · Client oder Prüfordner nicht verfügbar", "critical"
            )
        state.update(at=now, failed=True)
        db.put(slot, state)
    else:
        state = db.get(slot, {})
        if state.pop("failed", None):
            db.put(slot, state)
            if ctx.get("notify"):
                ctx["notify"](slot, name + " · Prüfung wieder verfügbar", "recovered")


def handle(db, ctx, op, p):
    if op == "list":
        return dict(names=list(db.get("clients", {})))
    name = p["name"]
    cfg, scope, opts = profile(db, name)
    slot = STORE + "." + scope
    if op != "load" and p.get("revision") != digest([cfg, opts]):
        raise Review("Zugang geändert")
    if op == "amule":
        import care23_profiles

        offset = p.get("offset", 0)
        if (
            not ctx["media_allowed"]()
            or cfg["kind"] != "amule"
            or type(offset) is not int
            or not 0 <= offset <= 1000
            or offset % 8
        ):
            raise Review("aMule-Seite oder Wartungszeit prüfen")
        session = music_clients.Session(cfg, ctx)
        try:
            rows = list(care23_profiles._amule(session, offset))
        finally:
            session.http.close()
        missing = sum(not row["path"] for row in rows)
        return dict(
            total=len(rows),
            unresolved=missing,
            offset=offset,
            rows=[
                dict(
                    name=_clean(row["name"]),
                    state=_clean(row["state"]),
                    category=_clean(row["category"]),
                    folder=_clean(row["path"] or "")[:500],
                    finished=row["complete"],
                )
                for row in rows
            ],
        )
    if op == "save":
        opts = validate(ctx, opts, p)
        if opts["proxy_header"] and (
            not opts["basic"] or not cfg["url"].startswith("https://")
        ):
            raise Review("Zusatzkopf nur über HTTPS mit separater Anmeldung")
        db.put(slot, opts)
    elif op == "ack" and p.get("confirm") is True:
        k = slot + (".test" if opts["dry"] else ".live")
        state = db.get(k, {})
        state.pop("pending", None)
        db.put(k, state)
    elif op in ("preview", "apply"):
        return run(db, ctx, name, cfg, scope, opts, op, p, int(time.time()))
    elif op != "load":
        raise Review("Aktion unbekannt")
    result = readonly(db, name, slot)
    result["blocked"] = bool(
        db.get(slot + (".test" if opts["dry"] else ".live"), {}).get("pending")
    )
    return result


def guarded(db, ctx, arr, queue):
    """Match queue IDs once against the chosen download client. Absence never implies deletion."""
    name = arr.get("client_guard")
    if not name or not queue:
        return None
    import care24_clients as clients
    import care24_rpc as rpc
    import care23_seeding as qb
    import collections

    cfg = db.get("clients", {}).get(name)
    if not cfg or cfg.get("category") != arr["category"]:
        raise Review("Downloadclient oder Kategorie stimmt nicht überein")
    wanted = {
        r.get("downloadId", "").casefold()
        for r in queue
        if isinstance(r.get("downloadId"), str)
    }

    def inspect(items, session):
        result = {}
        counts = collections.Counter(t["id"].casefold() for t in items)
        if cfg["kind"] == "qbittorrent" and len(items) >= 500:
            raise Review("Clientliste unvollständig")
        for t in items:
            key = t["id"].casefold()
            if (
                key not in wanted
                or counts[key] != 1
                or t["category"] != arr["category"]
            ):
                continue
            summary = dict(
                status=_clean(str(t.get("state")))[:50],
                private=t.get("private"),
                error=fault(t),
            )
            if arr.get("client_filter"):
                if not ctx["media_allowed"]() or len(result) >= 25:
                    raise Review("Prüfung auf 25 Aufträge pro Instanz beschränken")
                if session is None:
                    raise Review("Filter auf Torrent-Client anwenden")
                summary["blocked"] = clients.manifest(session, t, arr)["hits"]
            result[key] = summary
        return result

    if cfg["kind"] == "qbittorrent":
        return qb._samples(cfg, ctx, inspect)
    if cfg["kind"] in rpc.SUPPORTED:
        return rpc.Client(cfg, ctx).inspect(cfg, inspect)
    return inspect(music_clients.inspect(cfg, ctx), None)


def filters(ctx, p):
    """Offline lists or operator-published HTTPS URLs. Never execute expressions from a list."""
    import requests, json

    root = Path(ctx["root"]) / "cleanup-lists"
    if not root.is_dir() or root.is_symlink():
        return dict(names=[])
    allowed = {}
    for file in root.glob("*.txt"):
        if (
            not file.is_symlink()
            and file.is_file()
            and re.fullmatch("[a-zA-Z0-9._-]{1,60}", file.name)
        ):
            allowed[file.name] = file
    sources = root / "sources.json"
    if (
        sources.is_file()
        and not sources.is_symlink()
        and sources.stat().st_size <= 65536
    ):
        for name, link in json.loads(sources.read_text()).items():
            if re.fullmatch("[a-zA-Z0-9._-]{1,60}", name) and origin(link).startswith(
                "https://"
            ):
                allowed["https/" + name] = link
    if not p.get("name"):
        return dict(names=sorted(allowed))
    ref = allowed.get(p["name"])
    if not ref:
        raise Review("Liste nicht verfügbar")
    if isinstance(ref, str):
        with requests.Session() as s:
            s.trust_env = False
            import care25_transport
            care25_transport.configure(s, public=care25_transport.current.get() or care25_transport.DEFAULT)
            with s.get(ref, timeout=min(8,care25_transport.timeout(8)), stream=True, allow_redirects=False) as r:
                if r.status_code != 200:
                    raise Review("Liste nicht verfügbar")
                raw = r.raw.read(65537, decode_content=True)
    else:
        with ref.open("rb") as f:
            raw = f.read(65537)
    if len(raw) > 65536:
        raise Review("Liste zu groß")
    patterns = sorted(
        set(
            t.strip()
            for t in raw.decode("utf-8-sig").splitlines()
            if t.strip() and not t.strip().startswith("#")
        )
    )
    if not 1 <= len(patterns) <= 50 or any(
        not t.isprintable() or "," in t or len(t) > 128 for t in patterns
    ):
        raise Review("1 bis 50 Namensmuster wählen")
    return dict(patterns=patterns)
