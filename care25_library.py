"""Integrated Beets workbench. Beets-Flask MIT ports and copyright in third_party/care/beets.
No arbitrary server path is accepted from a web request. Writes are isolated in the operator's
named profile. Native Beets handles its own library through a short-lived Python process.
"""

from pathlib import Path
from contextlib import closing
from collections import defaultdict
import sqlite3, os, shutil, hashlib, time, secrets, json, subprocess, tempfile, shlex, re
import yaml
import care23_beets as staged
import care24_inbox as inbox
import care24_media
import care25_tags as tags
import care25_art as art
import music_audio
from music_audio import Review, digest, norm, relative
import music_trash23

STORE = "care25.beets"
DEFAULT = dict(
    profile="Standard",
    database="library.db",
    directory="Musik",
    tmp="Arbeit",
    config="config.yaml",
    wait=10,
    console=False,
    start="Uploads",
    parallel=1,
    bootlegs=[],
    preview=[],
    auto=[],
    ignore=[],
    delay=300,
    online=False,
    scan=False,
    minutes=60,
    providers=[],
    destinations=[],
    overlay="",
    lyrics=False,
    lyrics_minutes=720,
    replace_lrc=False,
    embed=False,
)
PART = r"[a-zA-Z0-9ÄÖÜäöüß][a-zA-Z0-9ÄÖÜäöüß ._-]{0,62}"


def profile(db):
    return DEFAULT | db.get(STORE, {})


def root(ctx, cfg):
    root = Path(ctx["root"])
    for name in ("beets25", cfg["profile"]):
        if not re.fullmatch(PART, name):
            raise Review("Ungültiger Profilname")
        root /= name
        root.mkdir(mode=0o700, exist_ok=True)
        if root.is_symlink() or not root.is_dir():
            raise Review("Profilordner prüfen")
    return root


def child(path):
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise Review("Ordner nicht verfügbar")
    return path


def check_file(path):
    if (
        path.is_symlink()
        or path.exists()
        and (not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise Review("Ungültige Zieldatei")
    return path


def relpath(base, path):
    for part in path.split("/"):
        if not re.fullmatch(PART, part):
            raise Review("Profilpfad prüfen")
        base = child(base / part)
    return base


def scope(c):
    return digest([c["profile"], c["database"], c["directory"]])[:24]


def approved(ctx, c):
    file = root(ctx, c) / "cover-sources.json"
    if not file.exists():
        return {}
    check_file(file)
    if file.stat().st_size > 8000:
        raise Review("Zu viele Bildquellen")
    sources = json.loads(file.read_text())
    for name, obj in sources.items():
        if not re.fullmatch("[a-z][a-z0-9_-]{1,24}", name) or "{id}" not in obj["url"]:
            raise Review("Bildvorlage prüfen")
        art.validate(obj["url"], [obj["host"]])
    return {k: v for k, v in sources.items() if k in c["providers"]}


def validate(c):
    if set(c) != set(DEFAULT) or any(
        type(c[k]) is not type(v) for k, v in DEFAULT.items()
    ):
        raise Review("Einstellungen prüfen")
    if c["profile"].casefold() in ("plugins", "archives", "cache", "runtime") or any(
        k in (c["tmp"].split("/")[0], c["directory"].split("/")[0])
        for k in ("Sicherungen", "cover-sources.json", c["database"], c["config"])
    ):
        raise Review("Reservierter Ordnername")
    if (
        not all(re.fullmatch(PART, c[k]) for k in ("profile", "database", "config"))
        or not c["database"].endswith((".db", ".blb", ".sqlite", ".sqlite3"))
        or not c["config"].endswith((".yaml", ".yml"))
    ):
        raise Review("Datenbank und Konfigurationsnamen prüfen")
    for k in ("directory", "tmp", "start"):
        inbox.folder(c[k])
        if any(not re.fullmatch(PART, s) for s in c[k].split("/")):
            raise Review("Ordnernamen prüfen")
    if c["tmp"].split("/")[0] == c["directory"].split("/")[0]:
        raise Review("Getrennte Bereiche für Arbeits- und Bibliotheksdateien wählen")
    if not (
        1 <= c["wait"] <= 90
        and 1 <= c["parallel"] <= 4
        and 0 <= c["delay"] <= 604800
        and 5 <= c["minutes"] <= 10080
        and 30 <= c["lyrics_minutes"] <= 10080
    ):
        raise Review("Anzahl oder Intervall prüfen")
    for k in ("bootlegs", "preview", "auto", "ignore", "providers", "destinations"):
        if len(c[k]) > 50 or any(
            type(s) is not str or len(s) > 150 or not s.isprintable() or not s
            for s in c[k]
        ):
            raise Review("Listenwerte prüfen")
    folders = c["bootlegs"] + c["preview"] + c["auto"]
    if len(set(folders)) != len(folders):
        raise Review("Nur eine Regel pro Eingang")
    for name in folders:
        inbox.folder(name)
    routes(c)
    return c


def target_folder(value):
    if isinstance(value,str) and value.startswith("@"):
        from beets31 import mapped
        mapped(value)
        return value
    inbox.folder(value)
    if any(
        not re.fullmatch(PART, s) or re.fullmatch("[a-f0-9]{32}", s) or s.endswith(".")
        for s in value.split("/")
    ):
        raise Review("Unterordner des Bibliotheksprofils wählen")
    return value


def routes(c):
    result = {}
    for text in c.get("destinations", []):
        source, sep, dest = text.partition("=>")
        name = inbox.folder(source.strip())
        if not sep or name in result:
            raise Review(
                "Pro Eingang genau eine Regel im Format Eingang => Zielordner verwenden"
            )
        result[name] = target_folder(dest.strip())
    return result


def destination(c, p, rows):
    mapping = routes(c)
    target = p.get("target", "")
    if target != "":
        return target_folder(target)
    chosen = set()
    for row in rows:
        parts = inbox.folder(row.get("inbox24", "Uploads")).split("/")
        # A specific path overrides the parent, never match sibling prefixes.
        chosen.add(
            next(
                (
                    mapping["/".join(parts[:i])]
                    for i in range(len(parts), 0, -1)
                    if "/".join(parts[:i]) in mapping
                ),
                "",
            )
        )
    if len(chosen) != 1:
        raise Review("Unterschiedliche Ordnerregeln. Gemeinsames Ziel angeben.")
    return chosen.pop()


def paths(ctx, c):
    base = root(ctx, c)
    return (
        check_file(base / c["database"]),
        relpath(base, c["directory"]),
        relpath(base, c["tmp"]),
    )


def backup(ctx, c):
    dbfile, _, _ = paths(ctx, c)
    if not dbfile.is_file() or dbfile.stat().st_size == 0:
        return
    directory = child(dbfile.parent / "Sicherungen")
    if shutil.disk_usage(directory).free < dbfile.stat().st_size + 128 * 1024**2:
        raise Review("Speicher für SQLite-Sicherung fehlt")
    name = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4) + ".sqlite"
    target = directory / name
    with (
        closing(
            sqlite3.connect(dbfile.as_uri() + "?mode=ro", uri=True, timeout=c["wait"])
        ) as src,
        closing(sqlite3.connect(target)) as dst,
    ):
        started = time.monotonic()

        def guard(*args):
            if time.monotonic() - started > c["wait"] + 30:
                raise Review("Sicherung wartet auf Datenbank")

        src.backup(dst, pages=128, progress=guard)
        if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise Review("Sicherung nicht bestätigt")
    return name


def run(ctx, c, op, **params):
    f, base, tmp = paths(ctx, c)
    import beets_runtime25

    if os.getenv("BA_BEETS_VENV"):
        py = beets_runtime25.runtime("BA_BEETS_VENV")
    else:
        exe = shutil.which("beet")
        if not exe:
            raise Review("Beets ist im Image nicht installiert")
        py = Path(exe).with_name("python3")
    if not py.is_file():
        raise Review("Beets-Laufzeit fehlt")
    if op != "plugins" and f.exists():
        for suffix in ("-wal", "-shm", "-journal"):
            check_file(f.with_name(f.name + suffix))
        with closing(sqlite3.connect(f, timeout=c["wait"])) as db:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
        if not (
            f.parent / (".known-" + digest([c["database"], f.stat().st_ino]))
        ).is_file():
            backup(ctx, c)
    data = dict(op=op, file=str(f), base=str(base), **params)
    with tempfile.TemporaryDirectory(dir=tmp) as home:
        env = (
            dict(
                HOME=home,
                BEETSDIR=home,
                LANG="C.UTF-8",
                PATH=os.environ.get("PATH", "/usr/bin:/bin"),
                OMP_NUM_THREADS="1",
                OPENBLAS_NUM_THREADS="1",
            )
            | beets_runtime25.env()
        )
        try:
            import care26_search
            execute=care26_search.runner(ctx,data.pop('session',None)) if op == 'query' else subprocess.run
            result = execute(
                [
                    str(py),
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("care25_beets.py").resolve()),
                ],
                input=json.dumps(data).encode(),
                capture_output=True,
                timeout=60 + c["wait"],
                env=env,
                cwd=home,
                check=True,
                **beets_runtime25.identity(),
            )
            out = json.loads(result.stdout)
        except care26_search.Cancelled:
            return dict(rows=[],more=False,cancelled=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Review(
                "Beets-Auftrag nicht bestätigt. Datenbank, Zuordnung und Ausdruck prüfen."
            ) from None
    if op == "plugins":
        return out
    mark = check_file(f.parent / (".known-" + digest([c["database"], f.stat().st_ino])))
    if not mark.exists():
        mark.touch(mode=0o600)
    return out


def overlay(text):
    """Only import fields are editable. A profile cannot enable plugins, commands or host paths."""
    if not text.strip():
        return {}
    if len(text) > 8000:
        raise Review("Beets-Einstellungen kürzen")
    try:
        depth = 0
        for token in yaml.scan(text):
            if isinstance(
                token,
                (yaml.tokens.AnchorToken, yaml.tokens.TagToken, yaml.tokens.AliasToken),
            ):
                raise Review("Nur einfache YAML-Felder verwenden")
            if isinstance(
                token,
                (
                    yaml.tokens.FlowMappingStartToken,
                    yaml.tokens.BlockMappingStartToken,
                    yaml.tokens.FlowSequenceStartToken,
                    yaml.tokens.BlockSequenceStartToken,
                ),
            ):
                depth += 1
                if depth > 8:
                    raise Review("Beets-Einstellungen zu tief verschachtelt")
            if isinstance(
                token,
                (
                    yaml.tokens.BlockEndToken,
                    yaml.tokens.FlowMappingEndToken,
                    yaml.tokens.FlowSequenceEndToken,
                ),
            ):
                depth -= 1
        obj = yaml.safe_load(text)
    except yaml.YAMLError:
        raise Review("YAML-Einstellungen prüfen") from None
    if type(obj) is not dict or set(obj) - {"ignore", "match"}:
        raise Review("Nur ignore und match im Beets-Profil anpassen")
    values = obj.get("ignore", [])
    if (
        type(values) is not list
        or len(values) > 50
        or any(
            type(v) is not str or len(v) > 150 or not v or not v.isprintable()
            for v in values
        )
    ):
        raise Review("Ungültige Ignoriermuster")
    match = obj.get("match", {})
    if (
        type(match) is not dict
        or set(match) - {"strong_rec_thresh", "medium_rec_thresh", "rec_gap_thresh"}
        or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in match.values())
    ):
        raise Review("Schwellen von 0 bis 1 wählen")
    return obj


def config(ctx, c):
    file = check_file(root(ctx, c) / c["config"])
    raw = {}
    if file.exists():
        if file.stat().st_size > 65536:
            raise Review("Konfigurationsdatei zu groß")
        raw = yaml.safe_load(file.read_text()) or {}
        if type(raw) is not dict:
            raise Review("Beets-Konfiguration prüfen")
    result = {
        "ignore": raw.get("ignore", []),
        "plugins": raw.get("plugins", []),
        "match": raw.get("match", {}),
    }
    if type(result["plugins"]) is str:
        result["plugins"] = result["plugins"].split()
    if any(
        not isinstance(result[k], list)
        or any(
            type(t) is not str or not t.isprintable() or len(t) > 150 for t in result[k]
        )
        or len(result[k]) > 100
        for k in ("ignore", "plugins")
    ):
        raise Review("Ignoriermuster oder Pluginliste prüfen")
    result["match"] = {
        k: v
        for k, v in result["match"].items()
        if k in ("strong_rec_thresh", "medium_rec_thresh", "rec_gap_thresh")
        and type(v) in (float, int)
        and 0 <= v <= 1
    }
    extra = overlay(c.get("overlay", ""))
    result["match"].update(extra.get("match", {}))
    result["ignore"] = result["ignore"] + extra.get("ignore", [])
    return result


def status(db, ctx):
    c = profile(db)
    conf = config(ctx, c)
    providers = ["MusicBrainz", "Spotify", "Bandcamp", "Discogs", *approved(ctx, c)]
    options = {k: v for k, v in c.items() if k in DEFAULT}
    uploads = inbox.snapshot(db)["folders"]
    used = {
        i
        for j in db.get(STORE + ".receipts." + scope(c), [])
        if not j.get("undone")
        for i in j["sources"]
    }
    for f in uploads.values():
        for row in f["rows"]:
            row["managed"] = row["id"] in used
        f["managed"] = sum(r["managed"] for r in f["rows"])
    drafts = db.get(STORE + ".drafts." + scope(c), [])
    return dict(
        config=options,
        revision=digest(c),
        sources=providers,
        actions=tags.ACTIONS,
        fields=tags.FIELDS,
        reference="Beets-Flask 2.0.0 · 27a7102d",
        drafts=drafts,
        tagged=sum(
            bool(x["rows"]) and x["tagged"] == len(x["rows"]) for x in uploads.values()
        ),
        yaml=yaml.safe_dump(
            dict(books_audio=options, beets=conf), allow_unicode=True, sort_keys=False
        ),
        folders=uploads,
        receipts=db.get(STORE + ".receipts." + scope(c), [])[:40],
        watch=db.get(STORE + ".watch." + scope(c), {}),
        queue=db.get(STORE + ".queue." + scope(c), [])[:50],
    )


def query(db, ctx, c, p):
    q = p.get("q", "")
    if type(q) is not str or len(q) > 260 or q and not q.isprintable():
        raise Review("Suchanfrage prüfen")
    parts = shlex.split(q)
    if len(parts) > 24 or any(
        "::" in t or t.startswith(":") or "/" in t or "\\" in t or t.startswith("path:")
        for t in parts
    ):
        raise Review(
            "Beets-Felder verwenden. Freie Pfade und reguläre Ausdrücke sind nicht zugelassen."
        )
    offset = p.get("offset", 0)
    if type(offset) is not int or not 0 <= offset <= 1000000:
        raise Review("Seite prüfen")
    result = run(
        ctx, c, "query", terms=parts, albums=p.get("albums") is True, offset=offset,session=p.get('session'), console=p.get("console") is True and c["console"]
    )
    for r in result["rows"]:
        if r.get("filekey"):
            from care26_playback import source
            key=r.pop("filekey")
            ref = db.get(STORE + ".media." + key)
            if ref and ref["scope"] == scope(c):
                r["audio"] = ref["id"]
            elif source(db,c,key):
                r["listen"]=key
    return result


def entries(db, p):
    ids = p.get("ids")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= min(80, db.config["max_tracks"])
        or not all(isinstance(item, str) for item in ids)
        or len(set(ids)) != len(ids)
    ):
        raise Review("1 bis 80 unterschiedliche geprüfte Titel wählen")
    rows = [staged.source(db, k) for k in ids]
    from imports25_audio import allowed
    available=music_audio.AUDIO|allowed(db)
    if any(
        r["status"] != "inspected"
        or r.get('ext') not in available
        or r.get("job")
        or r.get("batch")
        or r.get("parent")
        or r.get("derived")
        or not r.get("proof", {}).get("pcm")
        for r in rows
    ):
        raise Review("Nur freie, geprüfte Eingänge in zugelassenen Formaten verwenden")
    return rows


def compare(items, release, parallel=1):
    if parallel > 1 and len(items) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(4, parallel)) as pool:
            return [r[0] for r in pool.map(lambda it: compare([it], release, 1), items)]
    from difflib import SequenceMatcher

    scored = []
    for item in items:
        source = item["proof"]["tags"]
        duration = round(item["proof"]["samples"] * 1000 / item["proof"]["rate"])
        candidates = []
        for t in release["tracks"]:
            name = SequenceMatcher(
                None, norm(source.get("title")), norm(t["title"])
            ).ratio()
            artist = SequenceMatcher(
                None, norm(source.get("artist")), norm(t["artist"])
            ).ratio()
            diff = abs(duration - t["duration"]) if t.get("duration") else None
            duration_score = 0 if diff is None else max(0, 1 - diff / 12000)
            known = source.get("musicbrainz_trackid") and source[
                "musicbrainz_trackid"
            ] == t.get("recording")
            num = str(source.get("tracknumber", "")).split("/")[0]
            score = (
                100
                if known
                else round(
                    50 * name
                    + 20 * artist
                    + 25 * duration_score
                    + 5 * (str(t["track"]) == num)
                )
            )
            candidates.append(dict(**t, score=score, difference=diff, position=num))
        choices = sorted(candidates, key=lambda x: -x["score"])[:5]
        unique = (
            choices
            and choices[0]["score"] >= 75
            and (len(choices) == 1 or choices[1]["score"] < choices[0]["score"])
        )
        scored.append(
            dict(
                id=item["id"],
                file=item["name"],
                choices=choices,
                suggested=choices[0]["id"] if unique else None,
            )
        )
    return scored


def build(db, ctx, c, p):
    rows = entries(db, p)
    opts = tags.validate(p.get("actions", tags.ACTIONS))
    dup = p.get("duplicate", "skip")
    if dup not in ("skip", "keep", "merge", "replace"):
        raise Review("Dublettenbehandlung auswählen")
    changes = p.get("changes", {})
    if not isinstance(changes, dict) or not set(changes) <= set(p["ids"]):
        raise Review("Änderungen zuordnen")
    data = []
    import care32_inline
    for row, t in zip(rows, care32_inline.values(rows, opts, changes), strict=True):
        data.append(
            dict(
                id=row["id"],
                source=row["name"],
                tags=t,
                file=tags.filename(
                    row["name"],
                    t,
                    ".mp3" if opts["convert"] else row["ext"] if row["ext"] in music_audio.AUDIO else ".flac",
                    opts["rename"],
                ),
            )
        )
    # LRC sidecars may be created later by lyrics_tick even when disabled now.
    # A .flac and an .mp3 with identical stems must never share one LRC path.
    if len({norm(Path(r["file"]).stem) for r in data}) != len(data):
        for i, row in enumerate(data):
            row["file"] = f"{i + 1:03d} - " + row["file"]
    target = destination(c, p, rows)
    from beets31 import mapping_id
    return rows, dict(
        rows=data,
        duplicate=dup,
        actions=opts,
        target=target,
        proof=digest([rows, c, data, opts, dup, target, mapping_id(target)]),
    )


def keyfile(path):
    return hashlib.sha256(os.fsencode(str(path))).hexdigest()


def managed_file(ctx, rec):
    cfg = rec["profile"]
    if cfg.get("external"):
        from beets31 import mapped, mapping_id
        if mapping_id(cfg["external"])!=cfg.get("mapping"):
            raise Review("Geänderte Zielbindung prüfen")
        base=mapped(cfg["external"],touch=True)
        if [base.stat().st_dev,base.stat().st_ino]!=cfg.get("origin"):
            raise Review("Bibliothek gewechselt")
    else:
        base = paths(ctx, cfg)[1]
    folder = rec["folder"]
    name = rec["name"]
    if not re.fullmatch("[0-9a-f]{32}", folder) or name != Path(name).name or not name:
        raise Review("Zieldatei prüfen")
    if (base / folder).is_symlink():
        raise Review("Ungültiger Katalogpfad")
    return base / folder / name


def media(db, ctx, key):
    rec = db.get(STORE + ".audio." + key)
    if not rec:
        import care26_playback
        rec=db.get(care26_playback.SLOT)
        if rec and (rec['expires']<=time.time() or rec['scope']!=scope(profile(db))):
            raise Review("Hörkopie abgelaufen")
    if not rec or rec["id"] != key:
        raise Review("Aufnahme nicht verfügbar")
    return dict(rec, root=managed_file(ctx, rec).parent.parent)


def ingest(db, ctx, c, p, automatic=False):
    items, result = build(db, ctx, c, p)
    if result["proof"] != p.get("proof") or p.get("confirm") is not True:
        raise Review("Übernahme erneut prüfen und bestätigen")
    if db.pending() or not ctx["media_allowed"]():
        raise Review("Auf freien Wartungszeitraum warten")
    f, base, tmp = paths(ctx, c)
    external=result["target"].startswith("@")
    if external:
        from beets31 import mapped, mapping_id
        base=mapped(result["target"],touch=True)
    elif result["target"]:
        base = relpath(base, result["target"])
    if sum(t["size"] for t in items) * 2 + 128 * 1024**2 > shutil.disk_usage(base).free:
        raise Review("Speicher für Arbeitskopien fehlt")
    opts = result["actions"]
    if opts["cover"] and not c["online"]:
        raise Review("Online-Zugriff deaktiviert")
    cover = (
        art.load(opts["cover"], opts["cover_size"], approved(ctx, c))[1]
        if opts["cover"]
        else None
    )
    album = secrets.token_hex(16)
    records = {}
    with tempfile.TemporaryDirectory(dir=tmp) as work:
        for index, (row, spec) in enumerate(zip(items, result["rows"])):
            if not ctx["media_allowed"]():
                raise Review("Medienfenster geschlossen")
            file = Path(work) / (str(index) + row["ext"])
            from imports25_audio import allowed
            with care24_media.audio(row,extra_formats=allowed(db)) as (source, identity), file.open("xb") as out:
                shutil.copyfileobj(source, out, 256 * 1024)
                if care24_media.stamp(source.fileno()) != identity:
                    raise Review("Eingang verändert")
            if music_audio.sha256_file(file) != row["hash"]:
                raise Review("Kopierfehler")
            proof = row["proof"]
            # Only the confirmed output, not a redundant raw editor payload,
            # may trigger rewrites. Existing draft proofs remain compatible.
            edits = p.get("changes", {}).get(row["id"]) and any(
                proof["tags"].get(k) != v for k, v in spec["tags"].items())
            if opts != tags.ACTIONS or edits or row['ext'] not in music_audio.AUDIO:
                file, proof = tags.apply(
                    db, ctx, file, row, opts, spec["tags"], cover, automatic
                )
            final = base / album / spec["file"]
            cursor = secrets.token_hex(16)
            refs = {k: c[k] for k in ("profile", "directory", "tmp", "database")}
            if external:
                refs.update(external=result["target"], mapping=mapping_id(result["target"]),
                            origin=[base.stat().st_dev,base.stat().st_ino])
            elif result["target"]:
                refs["directory"] += "/" + result["target"]
            records[keyfile(final)] = dict(
                id=cursor,
                name=final.name,
                folder=album,
                hash=music_audio.sha256_file(file),
                status="inspected",
                size=file.stat().st_size,
                ext=file.suffix,
                proof=proof,
                profile=refs,
                scope=scope(c),
                source=row["id"],
                sourcefile=file.name,
            )
        prior = (
            backup(ctx, c)
            if result["duplicate"] in ("merge", "replace") and f.exists()
            else None
        )
        target = base / album
        target.mkdir(mode=0o700)
        committed = False
        try:
            for rec in records.values():
                src = Path(work) / rec["sourcefile"]
                out = target / rec["name"]
                shutil.move(src, out)
                if external and music_audio.sha256_file(out)!=rec["hash"]:
                    raise Review("Dateiübernahme nicht bestätigt")
                if src.with_suffix(".lrc").exists():
                    shutil.move(src.with_suffix(".lrc"), out.with_suffix(".lrc"))
            if not ctx["media_allowed"]():
                raise Review("Medienfenster geschlossen")
            committed = True
            answer = run(
                ctx,
                c,
                "import",
                paths=[str(target / r["name"]) for r in records.values()],
                duplicate=result["duplicate"],
            )
            if answer.get("skipped"):
                committed = False
                return dict(skipped=True)
            for name in answer["unused"]:
                if Path(name).parent == target and keyfile(name) in records:
                    Path(name).unlink()
                    Path(name).with_suffix(".lrc").unlink(missing_ok=True)
                    del records[keyfile(name)]
        finally:
            # Unknown DB outcome retains the new independent copies for review.
            if not committed:
                shutil.rmtree(target)
    for key, r in records.items():
        db.put(STORE + ".audio." + r["id"], r)
        db.put(STORE + ".media." + key, dict(id=r["id"], scope=r["scope"]))
    slot = STORE + ".receipts." + scope(c)
    receipt = dict(
        at=int(time.time()),
        folder=album,
        id=answer["album"],
        album=result["rows"][0]["tags"].get("album") or "(ohne Album)",
        sources=[r["source"] for r in records.values()],
        keys=[row["filekey"] for row in answer["tracks"]],
        copied=len(records),
        duplicate=result["duplicate"],
        managed=list(records),
        target=result["target"],
    )
    receipt["replaced"] = answer.get("replaced", [])
    if prior and receipt["replaced"]:
        # A failed optional rollback proof must not conceal a committed import.
        try:
            fingerprint = music_audio.sha256_file(f.parent / "Sicherungen" / prior)
            with closing(sqlite3.connect(f.as_uri() + "?mode=ro", uri=True)) as con:
                revision = affected(con, [receipt["id"]])[1]
        except (OSError, sqlite3.Error, Review):
            receipt["manual_snapshot"] = prior
        else:
            receipt.update(snapshot=prior, snapshot_sha=fingerprint, revision=revision)
    db.put(slot, [receipt] + db.get(slot, [])[:499])
    return receipt


def affected(con, ids):
    """Capture only the affected Beets entities, including all flexible attributes."""
    if not ids or len(ids) > 250 or any(type(i) is not int or i < 1 for i in ids):
        raise Review("Ungültige Albumzuordnung")
    marks = ",".join("?" * len(ids))
    data = {}
    h = hashlib.sha256()
    total = 0
    for table, field in (
        ("albums", "id"),
        ("items", "album_id"),
        ("album_attributes", "entity_id"),
        ("item_attributes", "entity_id"),
    ):
        within = (
            f"SELECT id FROM items WHERE album_id IN ({marks})"
            if table == "item_attributes"
            else marks
        )
        where = f"{field} IN ({within})"
        cursor = con.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY id", ids)
        cols = tuple(c[0] for c in cursor.description)
        h.update(repr((table, cols)).encode())
        rows = []
        for row in cursor:
            payload = repr(tuple(row)).encode()
            total += len(payload)
            if total > 8 * 1024 * 1024:
                raise Review("Zu viele Änderungen für die automatische Rücknahme")
            h.update(payload)
            rows.append(row)
        data[table] = dict(rows=rows, where=where, cols=cols)
    if len(data["albums"]["rows"]) != len(ids):
        raise Review("Katalog seit Übernahme geändert")
    return data, h.hexdigest()


def undo_replace(ctx, c, receipt):
    """Reverse only the import. Do not copy a full database over newer work."""
    f = paths(ctx, c)[0]
    name = receipt["snapshot"]
    if not re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{8}\.sqlite", name):
        raise Review("Sicherung prüfen")
    source = check_file(child(f.parent / "Sicherungen") / name)
    if (
        not source.exists()
        or music_audio.sha256_file(source) != receipt["snapshot_sha"]
    ):
        raise Review("Geänderte Sicherung")
    with closing(
        sqlite3.connect(source.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as src:
        old, proof = affected(src, receipt["replaced"])
    with (
        closing(
            sqlite3.connect(f.as_uri() + "?mode=rw", uri=True, timeout=c["wait"])
        ) as db,
        db,
    ):
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("BEGIN IMMEDIATE")
        ids = [receipt["id"]]
        current, signature = affected(db, ids)
        if signature != receipt["revision"] or any(
            old[k]["cols"] != current[k]["cols"] for k in current
        ):
            raise Review("Betroffene Alben seit Übernahme geändert")
        if db.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger'"
        ).fetchone()[0]:
            raise Review("Fremde Beets-Erweiterungen prüfen")
        for table in reversed(current):
            db.execute(f"DELETE FROM {table} WHERE {current[table]['where']}", ids)
        for table, group in old.items():
            marks = ",".join("?" * len(group["cols"]))
            db.executemany(f"INSERT INTO {table} VALUES ({marks})", group["rows"])
        if affected(db, receipt["replaced"])[1] != proof:
            raise Review("Rücknahme nicht bestätigt")


def undo(db, ctx, c, p):
    slot = STORE + ".receipts." + scope(c)
    history = db.get(slot, [])
    receipt = next(
        (x for x in history if x["folder"] == p.get("folder") and not x.get("undone")),
        None,
    )
    if (
        not receipt
        or receipt["duplicate"] in ("merge", "replace")
        and (
            "replaced" not in receipt
            or receipt["replaced"]
            and not receipt.get("snapshot")
        )
    ):
        raise Review("Zusammengeführte Alben über die Sicherung prüfen")
    if not ctx["media_allowed"]() or db.pending() or not p.get("confirm") is True:
        raise Review("Nur nach Freigabe im Wartungsfenster")
    copies = []
    if p.get("files") is True:
        for key in receipt["managed"]:
            ref = db.get(STORE + ".media." + key)
            r = media(db, ctx, ref["id"])
            path = managed_file(ctx, r)
            if r["folder"] != receipt["folder"] or key != keyfile(path):
                raise Review("Import nicht eindeutig")
            with care24_media.audio(r, True):
                pass
            copies.append((path, r, key))
    name = backup(ctx, c)
    if receipt.get("replaced"):
        undo_replace(ctx, c, receipt)
    else:
        run(ctx, c, "remove", album=receipt["id"], keys=receipt["keys"])
    receipt.update(undone=True, backup=name)
    db.put(slot, history)
    for path, row, key in copies:
        with care24_media.audio(row, True) as (source, identity):
            if path.lstat().st_ino != identity[1]:
                raise Review("Datei geändert")
            path.unlink()
        for k in (STORE + ".audio." + row["id"], STORE + ".media." + key):
            db.db.execute("DELETE FROM meta WHERE k=?", (k,))
        try:
            path.parent.rmdir()
        except OSError:
            pass  # Never remove additional files, covers, or lyrics.
    return receipt


def trash(db, p, c):
    ids = p.get("ids", [])
    receipts = db.get(STORE + ".receipts." + scope(c), [])
    known = {i for j in receipts if not j.get("undone") for i in j["sources"]}
    folders = []
    rules = db.get(inbox.STORE, {})
    if p.get("allFolders") is True or "folders" in p:
        # Inspect the full NVMe index. Do not equate filtered or paginated GUI
        # listings with all contents of an inbox.
        index = {}
        for (raw,) in db.db.execute("SELECT v FROM meta WHERE k LIKE 'audio-entry:%'"):
            item = json.loads(raw)
            if item.get("source", "upload") != "upload":
                continue
            name = item.get("inbox24", "Uploads")
            index.setdefault(name, []).append(item)
        requested = p.get("folders", [])
        if type(requested) is not list or len(requested) > 50:
            raise Review("Eingangsordner prüfen")
        picked = {inbox.folder(name) for name in requested}
        if p.get("allFolders") is True:
            picked = {
                name
                for name, group in index.items()
                if all(r["id"] in known for r in group)
            }
        if not picked or picked - set(index):
            raise Review("Keine vollständigen Eingangsordner gefunden")
        ids = []
        for name in sorted(picked):
            for r in index[name]:
                if inbox.hidden(r["name"], inbox.profile(db, name)):
                    raise Review("Ausgeblendete Dateien im Eingang zuerst prüfen")
                ids.append(r["id"])
            folders.append(name)
    elif p.get("all") is True:
        ids = sorted(i for i in known if db.get("audio-entry:" + i))
    rows = entries(db, {"ids": ids})
    proof = digest([rows, folders, rules])
    if p.get("confirm") is not True:
        return dict(count=len(rows), folders=folders, proof=proof)
    if proof != p.get("proof"):
        raise Review("Auswahl geändert")
    for r in rows:
        music_trash23._check(r)
    for r in rows:
        music_trash23.handle(
            db, "trash", dict(id=r["id"], signature=digest(r), confirm=True)
        )
    # Keep configured rules and the default upload root after removing their contents.
    for folder in folders:
        if folder in rules and rules[folder].get("rules") == inbox.DEFAULT:
            rules.pop(folder)
    if folders:
        db.put(inbox.STORE, rules)
    return dict(count=len(rows), folders=folders)


def terminal(db, ctx, c, p):
    import care32_console
    return care32_console.execute(db, ctx, c, p)


def handle(db, ctx, op, p):
    if op.startswith("work31_"):
        import beets31
        return beets31.handle(db,ctx,op[7:],p)
    c = profile(db)
    if op == "status":
        return status(db, ctx)
    if op == "plugins":
        if not ctx["media_allowed"]() or db.pending():
            raise Review("Bitte im Medienfenster prüfen")
        return run(ctx, c, "plugins")
    if op == "artist":
        name = p.get("name")
        offset = p.get("offset", 0)
        if (
            type(name) is not str
            or not name.strip()
            or len(name) > 240
            or not name.isprintable()
            or type(offset) is not int
            or not 0 <= offset <= 1000000
        ):
            raise Review("Interpreten und Seite prüfen")
        return run(ctx, c, "artist", name=name, offset=offset)
    if op in ("draft", "open", "batch"):
        return session(db, ctx, c, op, p)
    if op == "save":
        if p.get("revision") != digest(c) or p.get("confirm") is not True:
            raise Review("Einstellungen neu laden und bestätigen")
        new = validate(p["config"])
        if new["auto"] and not new["online"]:
            raise Review("Automatische Zuordnung erfordert Online-Zugriff")
        config(ctx, new)
        db.put(STORE, new)
        return status(db, ctx)
    if op in ("inline32", "save32", "preview32"):
        import care32_inline
        if op == "preview32":
            return care32_inline.preview(db, p)
        return care32_inline.fields(db, ctx, c, p if op == "save32" else None)
    if op == "terminal":
        return terminal(db, ctx, c, p)
    if op == "measure":
        from music22 import LIBRARY

        if not ctx["media_allowed"]() or db.pending() or p.get("confirm") is not True:
            raise Review("Für die Messung im Medienfenster bestätigen")
        return run(ctx, c, "measure", mount=str(LIBRARY))
    if op == "stats":
        result = run(ctx, c, "stats")
        _, base, _ = paths(ctx, c)
        result["directory"] = str(base)
        result["managedBytes"] = db.db.execute(
            "SELECT COALESCE(SUM(json_extract(v,'$.size')),0) FROM meta WHERE k LIKE ? AND json_extract(v,'$.scope')=?",
            (STORE + ".audio.%", scope(c)),
        ).fetchone()[0]
        return result
    if op == "query":
        return query(db, ctx, c, p)
    if op == "cancel":
        from care26_search import token
        return dict(session=token(p.get('session')),acknowledged=True)
    if op == "listen":
        from care26_playback import listen
        return listen(db,ctx,c,p)
    if op == "preview":
        return build(db, ctx, c, p)[1]
    if op == "import":
        return ingest(db, ctx, c, p)
    if op == "undo":
        return undo(db, ctx, c, p)
    if op == "trash":
        return trash(db, p, c)
    if op == "backup":
        return dict(file=backup(ctx, c))
    if op == "wave":
        r = media(db, ctx, p["id"])
        from care23_media import render

        return render(db, p, "peaks", managed=(managed_file(ctx, r), r))
    if op == "cover":
        r = media(db, ctx, p["id"])
        from care23_media import render

        return render(db, p, "cover", managed=(managed_file(ctx, r), r))
    if op == "prune_duplicates":
        from imports25_duplicate import handle as remove_duplicate

        return remove_duplicate(db, ctx, c, p)
    if op in ("orphans", "duplicates"):
        if not ctx["media_allowed"]():
            raise Review("Wartungsfenster geschlossen")
        result = run(ctx, c, "group" if op == "duplicates" else "missing")
        result["proof"] = digest([c, result])
        if not p.get("confirm") is True:
            return result
        if result["proof"] != p.get("proof") or db.pending():
            raise Review("Prüfung erneuern")
        name = backup(ctx, c)
        if op == "duplicates":
            if not any(x["ids"] == p.get("ids") for x in result["rows"]):
                raise Review("Gruppe wählen")
            outcome = run(ctx, c, "merge", ids=p["ids"])
        else:
            outcome = run(ctx, c, "missing", commit=True, expected=result["rows"])
        return dict(outcome, backup=name)
    if op in ("art", "candidates", "release", "resolve"):
        if not c["online"]:
            raise Review("Online-Zugriff zuerst im Profil freigeben")
        if op == "resolve":
            return dict(rows=art.related(p.get("url")))
        if op == "art":
            return art.preview(p["link"], approved(ctx, c))
        if op == "candidates":
            return dict(rows=art.candidates(p["artist"], p["album"]))
        result = art.release(p["id"])
        if p.get("ids"):
            result["matches"] = compare(entries(db, p), result, c["parallel"])
        return result
    if op == "rescan":
        if not ctx["media_allowed"]() or db.pending():
            raise Review("Erneute Prüfung wartet auf das Medienfenster")
        slot = STORE + ".queue." + scope(c)
        tasks = db.get(slot, [])
        ids = set(p.get("ids", []))
        fresh = [
            t
            for t in tasks
            if (
                t.get("status") not in ("review", "preview", "skipped")
                or ids
                and not ids.intersection(t["ids"])
            )
        ]
        db.put(slot, fresh)
        for stale in tasks:
            if stale not in fresh:
                db.db.execute(
                    "DELETE FROM meta WHERE k=?", (STORE + ".session." + stale["key"],)
                )
        schedule(db, ctx, c, int(time.time()))
        return status(db, ctx)
    if op == "sync":
        if not ctx["media_allowed"]() or db.pending() or p.get("confirm") is not True:
            raise Review("Freies Medienfenster und Freigabe erforderlich")
        return scan(db, ctx, c, int(time.time()))
    if op == "redis":
        import care25_queue

        return care25_queue.handle(db, ctx, p)
    raise Review("Unbekannter Beets-Auftrag")


def scan(db, ctx, c, now):
    """Import one missing Lidarr album at a time. Never modify originals or rerun a known manifest."""
    import music22

    api = music22.Lidarr(db.config, ctx)
    table = STORE + ".scan." + scope(c)
    info = db.get(table, {})
    artists = {
        a["id"]
        for a in api.get("artist")
        if not set(a.get("tags", [])) & set(db.config["protected_tags"])
    }
    albums = sorted(
        [
            a
            for a in api.get("album")
            if a.get("artistId") in artists
            and (a.get("statistics") or {}).get("trackFileCount", 0) > 0
        ],
        key=lambda a: a["id"],
    )
    if len(albums) > 10000:
        raise Review("Katalog zu groß für Sammelabfrage")
    remaining = [a for a in albums if a["id"] > info.get("cursor", 0)] or albums
    for album in remaining[:100]:
        fingerprint = digest(
            [
                db.config.get("url"),
                album["id"],
                album.get("foreignAlbumId"),
                album.get("lastInfoSync"),
                album.get("statistics"),
            ]
        )
        slot = table + ".album." + str(album["id"])
        info.update(cursor=album["id"])
        if db.get(slot) == fingerprint:
            continue
        files = api.get("trackfile", albumId=album["id"])
        if not files or len(files) > db.config["max_tracks"]:
            raise Review("Albumliste unvollständig oder zu umfangreich")
        ready = []
        stamps = []
        from contextlib import ExitStack

        with ExitStack() as stack:
            for file in files:
                if not ctx["media_allowed"]() or file.get("albumId") != album["id"]:
                    raise Review("Albumzuordnung oder Medienfenster prüfen")
                rel = relative(file["path"], db.config["library"])
                if rel.suffix.lower() not in (
                    ".flac",
                    ".mp3",
                    ".m4a",
                    ".opus",
                    ".ogg",
                    ".wav",
                    ".aac",
                ):
                    raise Review("Audioformat prüfen")
                fd = stack.enter_context(music_audio.opened(music22.LIBRARY, rel))
                if os.fstat(fd).st_size != file.get("size"):
                    raise Review("Dateigröße geändert")
                ready.append(str(music22.LIBRARY / rel))
                stamps.append(music_audio.stamp(os.fstat(fd)))
            result = run(ctx, c, "import", paths=ready, duplicate="skip")
        from care26_playback import authorized
        for path,file,stamp in zip(ready,files,stamps):
            if type(file.get('id')) is int and type(album['id']) is int:
                authorized(db,c,album["id"],file['id'],keyfile(path),stamp)
        db.put(slot, fingerprint)
        info.update(title=album["title"], at=now, added=not result.get("skipped"))
        break
    db.put(table, info)
    return info


def group_by_album(db, ctx, c):
    import fnmatch

    rules = config(ctx, c)
    ignore = c["ignore"] + rules["ignore"]
    done = {
        k
        for r in db.get(STORE + ".receipts." + scope(c), [])
        if not r.get("undone")
        for k in r["sources"]
    }
    result = defaultdict(list)
    for entry in staged.rows(db):
        if entry["id"] in done or any(
            fnmatch.fnmatchcase(entry["name"].casefold(), s.casefold()) for s in ignore
        ):
            continue
        row = staged.source(db, entry["id"])
        if (
            row.get("job")
            or row.get("batch")
            or row["status"] != "inspected"
            or row.get("parent")
            or row.get("derived")
            or not entry.get("group")
        ):
            continue
        name = row.get("inbox24", "Uploads")
        if inbox.hidden(entry["name"], inbox.profile(db, name)):
            continue
        result[(name, entry["group"])].append(row)
    return result


def session(db, ctx, c, op, p):
    """Reopen only snapshots of an inspected selection. Rebuild before each commit."""
    local = STORE + ".drafts." + scope(c)
    manual = db.get(local, [])
    tasks = db.get(STORE + ".queue." + scope(c), [])

    def store(key, request, preview):
        body = {
            k: request[k]
            for k in ("ids", "actions", "duplicate", "changes", "target")
            if k in request
        }
        if len(json.dumps(body)) > 160000:
            raise Review("Große Sitzung aufteilen")
        db.put(STORE + ".session." + key, dict(request=body, proof=preview["proof"]))

    if op == "draft":
        rows, preview = build(db, ctx, c, p)
        key = digest([scope(c), preview["proof"]])
        store(key, p, preview)
        row = dict(
            key=key,
            at=int(time.time()),
            count=len(rows),
            name=preview["rows"][0]["tags"].get("album") or "(ohne Album)",
        )
        manual = [row] + [r for r in manual if r["key"] != key]
        for old in manual[50:]:
            db.db.execute(
                "DELETE FROM meta WHERE k=?", (STORE + ".session." + old["key"],)
            )
        db.put(local, manual[:50])
        return row
    ready = {t["key"]: t for t in tasks if t["status"] == "preview"}
    keys = p.get("keys")
    if (
        type(keys) is not list
        or not 1 <= len(keys) <= 20
        or len(set(keys)) != len(keys)
    ):
        raise Review("Eine bis zwanzig Sitzungen wählen")
    prepared = []
    sources = set()
    for key in keys:
        if key not in ready and (
            op == "batch" or key not in {r["key"] for r in manual}
        ):
            raise Review("Sitzung nicht mehr verfügbar")
        entry = db.get(STORE + ".session." + key, {})
        if not entry:
            raise Review("Vorschau neu erstellen")
        req = entry["request"]
        _, preview = build(db, ctx, c, req)
        if preview["proof"] != entry["proof"] or sources.intersection(req["ids"]):
            raise Review("Sitzung aktualisieren. Eingang oder Profil geändert.")
        sources.update(req["ids"])
        if op == "open":
            return dict(request=req, preview=preview)
        if not req.get("changes"):
            raise Review("Stapelübernahme nur für eindeutige Online-Zuordnungen")
        prepared.append(dict(key=key, preview=preview))
    proof = digest(prepared)
    if p.get("confirm") is not True:
        return dict(proof=proof, albums=prepared)
    if proof != p.get("proof"):
        raise Review("Vorschau erneut bestätigen")
    if not ctx["media_allowed"]() or db.pending():
        raise Review("Auf das Medienfenster warten")
    for entry in prepared:
        task = ready[entry["key"]]
        task["status"] = "running"
        db.put(STORE + ".queue." + scope(c), tasks)
        try:
            data = db.get(STORE + ".session." + entry["key"])
            outcome = ingest(
                db, ctx, c, dict(data["request"], proof=data["proof"], confirm=True)
            )
            task["status"] = "skipped" if outcome.get("skipped") else "imported"
        except Exception:
            task.update(
                status="review",
                reason="Stapel angehalten. Bereits übernommene Alben in der Liste prüfen.",
            )
            raise
        finally:
            db.put(STORE + ".queue." + scope(c), tasks)
    return dict(processed=len(prepared))


def schedule(db, ctx, c, now):
    taskslot = STORE + ".queue." + scope(c)
    tasks = db.get(taskslot, [])
    # A previous process may have crashed after Beets committed. Never replay it.
    for task in tasks:
        if task.get("status") == "running":
            task.update(
                status="review",
                reason="Vorgang unterbrochen. Vor neuer Übernahme Katalog prüfen.",
            )
            db.put(taskslot, tasks)
    folder_modes = {f: k for k in ("preview", "auto", "bootlegs") for f in c[k]}
    if not folder_modes:
        return
    groups = group_by_album(db, ctx, c)
    for (name, group), items in groups.items():
        if (
            name not in folder_modes
            or max(r["created"] for r in items) + c["delay"] > now
        ):
            continue
        mode = folder_modes[name]
        key = digest([group, items, mode, c])
        if any(t["key"] == key for t in tasks):
            continue
        tasks.insert(
            0,
            dict(
                key=key,
                name=name,
                mode=mode,
                ids=[i["id"] for i in items],
                at=now,
                status="waiting",
                revision=digest(c),
            ),
        )
    for stale in tasks[250:]:
        db.db.execute(
            "DELETE FROM meta WHERE k=?", (STORE + ".session." + stale["key"],)
        )
    tasks = tasks[:250]
    db.put(taskslot, tasks)
    import care25_queue

    for task in care25_queue.ordered(db, ctx, tasks, scope(c)):
        if task["status"] != "waiting":
            continue
        task["status"] = "running"
        db.put(taskslot, tasks)
        try:
            if task["revision"] != digest(c):
                raise Review("Profil geändert")
            p = dict(ids=task["ids"])
            items = entries(db, p)
            if task["mode"] in ("auto", "preview") and c["online"]:
                mbids = {i["proof"]["tags"].get("musicbrainz_albumid") for i in items}
                if len(mbids) != 1:
                    raise Review("Gemeinsame MusicBrainz-Ausgabe fehlt")
                mbid = next(iter(mbids))
                if not mbid:
                    track = items[0]["proof"]["tags"]
                    artist = track.get("albumartist") or track.get("artist")
                    possible = [
                        v
                        for v in art.candidates(artist, track["album"])
                        if norm(v.get("artist")) == norm(artist)
                        and norm(v.get("title")) == norm(track["album"])
                        and len(items) == v.get("tracks")
                    ]
                    if len(possible) != 1:
                        raise Review("Keine eindeutige MusicBrainz-Ausgabe")
                    mbid = possible[0]["id"]
                    time.sleep(1.05)
                release = art.release(mbid)
                scores = compare(items, release, c["parallel"])
                quality = config(ctx, c)["match"]
                threshold = 100 * (
                    1
                    - min(
                        quality.get("strong_rec_thresh", 0.04),
                        quality.get("medium_rec_thresh", 1),
                    )
                )
                gap = 100 * quality.get("rec_gap_thresh", 0)
                if any(
                    len(s["choices"]) > 1
                    and s["choices"][0]["score"] - s["choices"][1]["score"] < gap
                    for s in scores
                ):
                    raise Review("Abstand zwischen zwei Vorschlägen zu gering")
                if (
                    len(items) != len(release["tracks"])
                    or len({s["suggested"] for s in scores}) != len(items)
                    or any(
                        not s["suggested"]
                        or s["choices"][0]["score"] < threshold
                        or s["choices"][0]["difference"] is None
                        or s["choices"][0]["difference"] > db.config["tolerance_ms"]
                        for s in scores
                    )
                ):
                    raise Review("Zuordnung nicht eindeutig")
                p["changes"] = {
                    s["id"]: dict(
                        artist=s["choices"][0]["artist"],
                        title=s["choices"][0]["title"],
                        album=release["title"],
                        albumartist=release["artist"],
                        musicbrainz_albumid=mbid,
                        musicbrainz_trackid=s["choices"][0]["recording"],
                        musicbrainz_releasetrackid=s["choices"][0]["id"],
                        discnumber=str(s["choices"][0]["disc"]),
                        tracknumber=str(s["choices"][0]["track"]),
                    )
                    for s in scores
                }
            preview = build(db, ctx, c, p)[1]
            task["preview"] = preview["proof"]
            if task["mode"] != "preview":
                outcome = ingest(
                    db, ctx, c, dict(p, proof=preview["proof"], confirm=True), True
                )
                task.update(status="skipped" if outcome.get("skipped") else "imported")
            else:
                task.update(status="preview", matched=bool(p.get("changes")))
                db.put(
                    STORE + ".session." + task["key"],
                    dict(request=p, proof=preview["proof"]),
                )
        except Exception as exc:
            task.update(
                status="review",
                reason=str(exc)[:180]
                if isinstance(exc, Review)
                else "Vorschau nicht bestätigt",
            )
        db.put(taskslot, tasks)
        break


def tick(db, ctx, now):
    import care26_playback
    import beets31
    beets31.tick(db,ctx,now)
    try:
        care26_playback.purge(db,ctx,now=now)
    except (Review,OSError):
        pass
    if not db.get(STORE) or not ctx["media_allowed"]() or db.pending():
        return
    c = profile(db)
    slot = STORE + ".watch." + scope(c)
    state = db.get(slot, {})
    for name, delay, active, call in (
        ("inbox", 1, c["bootlegs"] or c["preview"] or c["auto"], schedule),
        ("library", c["minutes"], c["scan"], scan),
        ("lyrics", c["lyrics_minutes"], c["lyrics"], lyrics_tick),
    ):
        if not active or now - state.get(name, {}).get("at", 0) < delay * 60:
            continue
        try:
            result = call(db, ctx, c, now)
            state[name] = dict(at=now, success=True, result=result)
        except Exception as err:
            state[name] = dict(
                at=now,
                success=False,
                reason=str(err)
                if isinstance(err, Review)
                else "Abgleich nicht bestätigt",
            )
        db.put(slot, state)


def lyrics_tick(db, ctx, c, now):
    slot = STORE + ".lyrics." + scope(c)
    last = db.get(slot, "")
    start = STORE + ".audio."
    query = "SELECT k FROM meta WHERE k LIKE ? AND k>? AND json_extract(v,'$.scope')=? ORDER BY k LIMIT 1"
    key = db.db.execute(query, (start + "%", last, scope(c))).fetchone()
    if not key:
        db.put(slot, "")
        return
    db.put(slot, key[0])
    row = db.get(key[0])
    path = managed_file(ctx, row)
    target = check_file(path.with_suffix(".lrc"))
    if target.exists() and not c["replace_lrc"] and not c["embed"]:
        return
    opts = dict(
        tags.ACTIONS, lrc=not target.exists() or c["replace_lrc"], embed=c["embed"]
    )
    with tempfile.TemporaryDirectory(dir=paths(ctx, c)[2]) as work:
        with care24_media.audio(dict(row, root=path.parent.parent), True) as (
            src,
            ident,
        ):
            temp = Path(work) / row["name"]
            with temp.open("xb") as f:
                shutil.copyfileobj(src, f)
            values = tags.tags(dict(row, name=path.name), opts)
            _, proof = tags.apply(db, ctx, temp, row, opts, values, automatic=True)
            if care24_media.stamp(src.fileno()) != ident or not ctx["media_allowed"]():
                raise Review("Arbeitskopie verändert")
            if opts["lrc"]:
                temp.with_suffix(".lrc").replace(target)
            if c["embed"]:
                row.update(
                    hash=music_audio.sha256_file(temp),
                    size=temp.stat().st_size,
                    proof=proof,
                )
                temp.replace(path)
                db.put(key[0], row)
    return dict(track=path.name)
