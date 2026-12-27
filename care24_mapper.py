"""Mapper helpers ported from beets_lidarr_cleanup.sh and beets-config.yaml.
GPLv3. See third_party/imports and CARE24.md. No sourcing shell or editing library files.
"""

import os
import re
import stat
from pathlib import Path
import shutil
import subprocess
import tempfile

import yaml
from music_audio import Review, digest
import imports23_mapper as mapper

SETTINGS = "care24.mapper"
MAPPER_ENV = Path("/scripts/config.env")
OVERRIDES = dict(
    group_albums=False,
    quiet_fallback="skip",
    genre_count=3,
    genre_weight=10,
    genre_source="album",
    genre_whitelist=[],
    original_year=False,
    medium_rec_thresh=0.25,
    rec_gap_thresh=0.25,
    track_length_grace=10,
    track_length_max=30,
)


def validated(raw):
    if not isinstance(raw, dict) or not set(raw) <= set(OVERRIDES):
        raise Review("Nur Felder der Mapper-Vorlage übernehmen")
    data = dict(OVERRIDES, **raw)
    for k in ("group_albums", "original_year"):
        if type(data[k]) is not bool:
            raise Review("Schalter im Mapper prüfen")
    for k in ("medium_rec_thresh", "rec_gap_thresh"):
        if type(data[k]) not in (int, float) or not 0 <= data[k] <= 1:
            raise Review("Abstände als Wert von 0 bis 1 eingeben")
    for k, lo, hi in [
        ("genre_count", 1, 12),
        ("genre_weight", 0, 100),
        ("track_length_grace", 0, 120),
        ("track_length_max", 1, 600),
    ]:
        if type(data[k]) is not int or not lo <= data[k] <= hi:
            raise Review("Grenzwert prüfen · " + k)
    if (
        data["track_length_max"] <= data["track_length_grace"]
        or data["genre_source"] not in ("album", "artist", "track")
        or data["quiet_fallback"] not in ("skip", "asis")
    ):
        raise Review("Grenzen, Genrequelle und Verhalten bei unklaren Treffern prüfen")
    names = data["genre_whitelist"]
    if (
        not isinstance(names, list)
        or len(names) > 500
        or any(
            type(n) is not str
            or n != n.strip()
            or not n
            or not n.isprintable()
            or len(n) > 80
            or n.startswith("#")
            for n in names
        )
    ):
        raise Review("Zulassungsliste prüfen")
    return data


def parse_yaml(raw):
    if not isinstance(raw, str) or not 0 < len(raw) <= 16384:
        raise Review("Höchstens 16 KiB für Einstellungen")
    try:
        # Allow scalar fields and simple sequences, no reference expansion or custom tags.
        for token in yaml.scan(raw):
            if isinstance(
                token,
                (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken),
            ):
                raise Review("Nur einfache YAML-Einstellungen erlaubt")
        return validated(yaml.safe_load(raw))
    except (yaml.YAMLError, RecursionError):
        raise Review("Ungültige YAML-Einstellungen") from None


def settings(db):
    value = db.get(SETTINGS, {})
    return value["overrides"] if value.get("scope") == digest(db.config) else OVERRIDES


def overlay(config, custom, home=None):
    if not custom:
        return config
    v = validated(custom)
    config["match"].update(
        {
            k: v[k]
            for k in (
                "medium_rec_thresh",
                "rec_gap_thresh",
                "track_length_grace",
                "track_length_max",
            )
        }
    )
    config["match"]["preferred"]["original_year"] = v["original_year"]
    config["import"].update(group_albums=v["group_albums"], quiet_fallback=v["quiet_fallback"])
    if "lastgenre" in config:
        cfg = config["lastgenre"]
        cfg.update(
            count=v["genre_count"],
            min_weight=v["genre_weight"],
            source=v["genre_source"],
        )
        if v["genre_whitelist"]:
            if home:
                path = Path(home) / "beets-genre-whitelist.txt"
                path.write_text("\n".join(v["genre_whitelist"]) + "\n", encoding="utf-8")
                cfg["whitelist"] = str(path)
            else:
                cfg["whitelist"] = "beets-genre-whitelist.txt"
    return config


def logs(rows):
    # Python port of sorted unique TODO minus (DONE union FAILED), with Beets results distinguished
    # from successful technical staging. A staged but unmatched folder is not a completed import.
    todos, done, failed, matched = set(), set(), set(), set()
    overall, beets = [], []
    for row in rows:
        path = row["folder"]
        if not path.isprintable():
            raise Review("Ordnername für den einzeiligen Export ungeeignet")
        task = row.get("beets", {})
        status = task.get("state")
        todos.add(path)
        if row.get("state") == "failed" or status == "failed":
            failed.add(path)
        elif row.get("state") in ("done", "existing") and status in (
            None,
            "preview",
            "corrections",
        ):
            done.add(path)
            if task.get("count", 0) > 0:
                matched.add(path)
        overall.append(f"{row.get('state')} | {path} | {row.get('reason', '')}")
        if task:
            beets.append(f"{status} | {path} | {task.get('count', 0)} | {task.get('reason', '')}")
    if done.intersection(failed):
        raise Review("Doppelter Ordnerstatus")
    groups = dict(
        todo=todos,
        done=done,
        failed=failed,
        matched=matched,
        remaining=todos - (done | failed),
    )
    result = {f"beets_{k}.log": sorted(v) for k, v in groups.items()}
    result.update({"beets_lidarr_cleanup.log": overall, "beets.log": beets})
    return dict(
        counts={k: len(v) for k, v in groups.items()},
        files={k: "".join(s + "\n" for s in lines) for k, lines in result.items()},
    )


def inspect_plugins(db, p):
    settings_value = settings(db)
    options = dict(
        db.get("imports23_options", mapper.OPTIONS),
        genres=p.get("genres") is True,
        featuring=p.get("featuring") is True,
        custom=settings_value,
    )
    active = mapper.beet_settings(options)
    status = "Beets nicht installiert"
    exe = shutil.which("beet")
    if exe:
        # Load the exact approved plugins in a fresh private library without starting an import.
        with tempfile.TemporaryDirectory(prefix="mapper-check-") as tmp:
            workspace = Path(tmp)
            config = workspace / "config.yaml"
            config.write_text(
                yaml.safe_dump(overlay(active, settings_value, workspace)),
                encoding="utf-8",
            )
            try:
                result = subprocess.run(
                    [exe, "-c", str(config), "-l", str(workspace / "db"), "version"],
                    cwd=tmp,
                    env={
                        "HOME": tmp,
                        "BEETSDIR": tmp,
                        "LANG": "C.UTF-8",
                        "PATH": os.getenv("PATH", "/usr/bin:/bin"),
                    },
                    timeout=15,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                status = result.stdout[:1024].decode(errors="replace").strip()
                if result.returncode or b"error" in result.stderr.lower():
                    status = "Beets oder Plugins konnten nicht geladen werden"
            except (OSError, subprocess.TimeoutExpired):
                status = "Beets-Prüfung fehlgeschlagen"
    return dict(
        status=status,
        plugins=active["plugins"],
        providers=["MusicBrainz"] + (["Last.fm"] if options["genres"] else []),
        config=yaml.safe_dump(mapper.beet_settings(options), allow_unicode=True, sort_keys=False),
        template=yaml.safe_dump(settings_value, allow_unicode=True, sort_keys=False),
        revision=digest([db.config, settings_value]),
    )


def import_env(db, ctx, p, apply):
    """Translate the original .env.example as plain assignments, never source shell code."""
    import music22
    from music_lidarr import origin
    from music_audio import relative

    try:
        fd = os.open(MAPPER_ENV, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_size > 16384
                or st.st_mode & 0o027
                or st.st_uid not in (0, os.geteuid())
            ):
                raise Review("Nur eine geschützte config.env verwenden.")
            text = f.read(16385).decode()
    except (OSError, UnicodeError):
        raise Review("Geschützte config.env in /scripts schreibgeschützt bereitstellen.") from None
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        if not sep or key not in ("API_KEY", "LIDARR_HOST", "ROOT_DIR", "BEETS_CONFIG") or key in values:
            raise Review("Mapper-Variablen prüfen.")
        value = re.split(r"\s+#", raw, maxsplit=1)[0].strip()
        if value[:1] in ('"', "'") and value[-1:] == value[:1]:
            value = value[1:-1]
        if not value or any(c in value for c in "$;|&\x60\\") or not value.isprintable():
            raise Review("Nur einfache Variablenwerte verwenden.")
        values[key] = value
    if not {"LIDARR_HOST", "ROOT_DIR", "API_KEY"} <= values.keys() or values["API_KEY"].startswith(
        "changeme"
    ):
        raise Review("Adresse, Schlüssel und Wurzelverzeichnis angeben.")
    address = origin(values["LIDARR_HOST"])
    folder = values["ROOT_DIR"]
    relative(folder, "/")
    overlay = None
    if "BEETS_CONFIG" in values:
        from imports25_legacy import read
        import imports25_mapper
        name = Path(values["BEETS_CONFIG"])
        if (name.parent != Path("/scripts") or name.suffix not in (".yaml",".yml")
                or not name.stem or name.name.startswith(".")):
            raise Review("Mapper-Vorlage direkt unter /scripts als YAML bereitstellen.")
        overlay = imports25_mapper.template(read(MAPPER_ENV.parent / name.name,strict=False))
    proof = digest([db.config, values,overlay])
    if apply:
        if p.get("confirm") is not True or p.get("proof") != proof or db.config["enabled"]:
            raise Review("Nur das deaktivierte Profil mit aktueller Vorschau ändern.")
        music22.configure(db, dict(url=address, library=folder, key=values["API_KEY"]), ctx)
        if overlay:
            db.put(SETTINGS,dict(scope=digest(db.config),overrides=parse_yaml(overlay["template"])))
            db.put("imports25.mapper_defaults",dict(scope=digest(db.config),flags=overlay["flags"]))
    return dict(address=address, library=folder, proof=proof, applied=apply,template=overlay)


def handle(db, ctx, action, p):
    if action in ("inspect_env", "apply_env"):
        return import_env(db, ctx, p, action == "apply_env")
    if action == "save":
        if p.get("revision") != digest([db.config, settings(db)]):
            raise Review("Mapper-Einstellungen neu laden")
        values = parse_yaml(p.get("template"))
        db.put(SETTINGS, dict(scope=digest(db.config), overrides=values))
    if action in ("inspect", "save"):
        return inspect_plugins(db, p)
    plan = db.get(mapper.PLAN, {})
    valid = plan.get("scope") == digest(db.config)
    if action == "logs":
        return logs(plan.get("rows", []) if valid else [])
    if action == "run":
        import music22

        flags = p.get("flags")
        if not isinstance(flags, str) or not set(flags.split()) <= {
            "--dry-run",
            "--resume-only",
            "--refresh-cache",
        }:
            raise Review("Unbekannte Mapper-Option")
        flags = set(flags.split())
        if "--dry-run" not in flags and (
            "--resume-only" not in flags or p.get("revision") != plan.get("revision")
        ):
            raise Review("Vorher den aktuellen Plan prüfen und mit --resume-only fortsetzen")
        if not db.config.get("enabled") or p.get("confirm") is not True:
            raise Review("Aktiven Musikzugang und Bestätigung prüfen")
        music_batch = mapper.music_batch
        music_batch.check_window(ctx)
        api = music22.Lidarr(db.config, ctx)
        if "--resume-only" in flags:
            if not valid or not plan.get("revision"):
                raise Review("Vor dem Fortsetzen eine Vorschau erstellen")
            if "--refresh-cache" in flags:
                mapper.known(db, api, True)
        else:
            if db.get("mapper23_active") or db.pending():
                raise Review("Vor dem neuen Scan laufende Importe abschließen")
            mapper.scan(db, api, ctx, dict(disk=True, refresh="--refresh-cache" in flags))
        if "--dry-run" not in flags:
            mapper.advance(
                db,
                api,
                ctx,
                dict(
                    revision=plan["revision"],
                    confirm=True,
                    disk=True,
                    limit=p.get("limit", 1),
                    beets=p.get("external") is True,
                    external=p.get("external") is True,
                    genres=p.get("genres") is True,
                    lastfm=p.get("lastfm") is True,
                    featuring=p.get("featuring") is True,
                ),
                "resume",
            )
        return mapper.state(db, {})
    raise Review("Ungültige Mapper-Aktion")
