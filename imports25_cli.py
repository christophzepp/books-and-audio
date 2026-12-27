"""Books & Audio command line. Port of Cleaner main.build_parser and
resolve_run_options (GPLv3), Lidarr AI Import cli.py, Importarr and
beets_lidarr_cleanup.sh. No secondary server or uncontrolled file writes.
"""

import argparse
import logging
import os
import select
import sys
import time
from pathlib import Path

import imports25_legacy as legacy
from imports24_cli import Operations, client, output
from third_party.imports.rules import FILTERS


def arguments(argv):
    p = argparse.ArgumentParser(description="Bücher & Audio · Music-Worker")
    p.add_argument(
        "command",
        nargs="?",
        choices=(
            "serve",
            "webhook",
            "mapper",
            "duplicates",
            "pipeline",
            "import",
            "resolve",
            "reconcile",
            "status",
            "report",
        ),
    )
    p.add_argument("paths", nargs="*")
    actions = p.add_mutually_exclusive_group()
    for switches in [
        ("--pipeline",),
        ("-c", "--cleanup"),
        ("--clients",),
        ("-u", "--review"),
        ("--stage",),
        ("--serve",),
        ("-m", "--missing-artists"),
    ]:
        actions.add_argument(*switches, action="store_true")
    for flag, opts in FILTERS.items():
        p.add_argument("-" + opts["flag"], "--" + flag, action="store_true")
    areas = p.add_mutually_exclusive_group()
    for short, long in (("-a", "--all"), ("-b", "--blackhole"), ("-t", "--torrents")):
        areas.add_argument(short, long, action="store_true")
    p.add_argument("--scope", choices=["both", "queue", "folders", "blackhole", "clients"])
    choices = p.add_mutually_exclusive_group()
    for flag, name, value in [
        ("-s", "--stay", "hold"),
        ("-d", "--delete", "filtered"),
        ("-f", "--failed", "failed"),
    ]:
        choices.add_argument(flag, name, dest="filtered", action="store_const", const=value)
    p.add_argument("-w", "--workers", type=int, choices=range(1, 9))
    p.add_argument("--target")
    p.add_argument("--artist-id")
    p.add_argument("--metadata", type=int)
    p.add_argument("--quality", type=int)
    p.add_argument("--monitor", default="none")
    p.add_argument("--tag", default="")
    p.add_argument("--search", action="store_true")
    p.add_argument("--preview-key")
    p.add_argument(
        "--drop-copy", type=int, help="Ältere, vollständig identische Beets-Profilkopie auswählen"
    )
    p.add_argument("--config", type=Path)
    p.add_argument("--env-file", type=Path)
    p.add_argument("--update-config", action="store_true")
    p.add_argument("--move-secrets", action="store_true")
    p.add_argument("--apply-config", action="store_true")
    p.add_argument("--retry", action="store_true")
    p.add_argument("--refresh-cache", action="store_true")
    p.add_argument("--resume-only", action="store_true")
    p.add_argument(
        "--external", action="store_true", help="Freigabe der Metadatenquellen für den Beets-Lauf"
    )
    p.add_argument("--write-tags", action="store_true")
    p.add_argument("--mark", action="store_true")
    p.add_argument("--rescan", action="store_true")
    p.add_argument("--archive-logs", action="store_true")
    p.add_argument("--ai", action="store_true")
    p.add_argument("--interval", type=int, default=600)
    p.add_argument("--host", help="Adresse für den separaten Eingang, standardmäßig 127.0.0.1")
    p.add_argument("--port", type=int, help="Port des Webhook-Eingangs, standardmäßig 8323")
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--interactive", action="store_true")
    p.add_argument("--prompt-timeout", type=int, default=30)
    p.add_argument("--default", choices=["keep", "skip"], default="skip")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--confirm", action="store_true", help="Auswahl produktiv vormerken")
    mode.add_argument("-n", "--dry-run", action="store_true", help="Nur prüfen (Standard)")
    p.add_argument("-q", "--quiet", action="store_true")
    p.add_argument("-o", "--output", "--json", type=Path)
    p.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    args = p.parse_args(argv)
    if not (
        1 <= args.timeout <= 3600 and 1 <= args.prompt_timeout <= 600 and 300 <= args.interval <= 2592000
    ):
        p.error("Zeitgrenze prüfen.")
    return args


def prompt(row, args):
    print(
        row["title"],
        row["reason"],
        row["action"],
        "[a]usführen, [b]ehalten, [ü]berspringen · " + str(args.prompt_timeout) + " s",
        file=sys.stderr,
        flush=True,
    )
    choice = ""
    if select.select([sys.stdin], [], [], args.prompt_timeout)[0]:
        choice = sys.stdin.readline().strip().casefold()
    return {"a": "apply", "b": "keep", "ü": "skip", "u": "skip"}.get(choice, args.default)


def artist(call, args):
    if not args.target:
        raise ValueError("Künstlernamen mit --target angeben")
    p = dict(kind="artist", term=args.target)
    if not args.artist_id:
        yield call("discovery_lookup", **p)
        return
    p.update(
        id=args.artist_id,
        metadata=args.metadata,
        quality=args.quality,
        monitor=args.monitor,
        tag=args.tag,
        search=args.search,
    )
    if args.confirm:
        if not args.preview_key:
            raise ValueError("Zuerst Vorschau abrufen und --preview-key angeben.")
        yield call("discovery_add", **p, key=args.preview_key)
    else:
        yield call("discovery_preview", **p)


def mapper(call, args):
    state = call("imports.care.mapper.status")
    if args.archive_logs:
        if not (args.confirm and state["available"]):
            raise ValueError("Gültiger Stapel und --confirm für den Protokollexport erforderlich")
        yield call("imports.care.mapper.archive", revision=state["revision"], confirm=True)
        return
    if not args.resume_only:
        state = call("imports.care.mapper.preview", refresh=args.refresh_cache)
    if args.confirm:
        if not args.external or not state["available"]:
            raise ValueError("Gültiger Stapel und Freigabe mit --external erforderlich.")
        state = call(
            "imports.care.mapper.resume",
            revision=state["revision"],
            external=True,
            confirm=True,
            refresh=args.refresh_cache and args.resume_only,
            retry=args.retry,
            write_confirm=args.write_tags or args.mark,
            flags={
                **state.get("flags", state["defaults"]),
                "write": args.write_tags,
                "mark": args.mark,
                "rescan": args.rescan,
            },
        )
    yield state


def maintenance(call, args, profile):
    which = args.scope or profile.get("scope")
    if args.cleanup or args.stage:
        which = "folders"
    if args.all:
        which = "both"
    if args.blackhole:
        which = "blackhole"
    if args.torrents:
        which = "queue"
    if args.clients:
        which = "clients"
    if args.review:
        which = "queue"
    options = {
        k: v
        for k, v in (
            ("workers", args.workers or profile.get("workers")),
            ("scope", which),
            ("filtered", args.filtered),
        )
        if v is not None
    }
    filters = [f for f in FILTERS if getattr(args, f)]
    if filters and args.confirm and not args.filtered:
        raise ValueError("Für produktive Filter --stay, --failed oder --delete ausdrücklich wählen.")
    if filters:
        options["extra_filters"] = filters
    if args.pipeline or args.command == "pipeline":
        if args.interactive:
            raise ValueError("Für die Einzelprüfung --review --interactive verwenden.")
        plan = call(
            "imports.care.pipeline.preview", target=args.target or "", options=options, mapper=args.external
        )
        yield plan
        if args.confirm:
            yield call(
                "imports.care.pipeline.start", token=plan["token"], confirm=True, external=args.external
            )
        return
    plan = call("imports.care.preview", target=args.target or "", options=options)
    candidates = []
    keep = []
    for row in plan["rows"]:
        if (
            args.stage
            and row["action"] != "stage"
            or args.cleanup
            and row["action"] in ("stage", "blackhole")
        ):
            continue
        if args.review and row.get("kind") != "held" and not row.get("job"):
            continue
        decision = prompt(row, args) if args.interactive else "apply"
        if decision == "keep" and row.get("job") and row["action"] in ("queue", "hold"):
            keep.append(row["key"])
        if decision == "apply" and row["action"] != "hold":
            candidates.append(row["key"])
        yield row
    if args.confirm and keep:
        call("imports.care.keep", token=plan["token"], confirm=True, keys=keep)
        if candidates:
            plan = call("imports.care.preview", target=args.target or "", options=options)
    if args.confirm and candidates:
        yield call("imports.care.apply", token=plan["token"], confirm=True, keys=candidates)


def invoke(call, args):
    profile = {}
    if args.config or args.apply_config:
        env = {**(legacy.envfile(args.env_file) if args.env_file else {}), **os.environ}
        bundle = legacy.load(args.config, env)
        info = call("imports.care.legacy.inspect", bundle=bundle)
        profile = info["config"]
        yield info
        if args.apply_config:
            if not args.confirm:
                raise ValueError("Konfigurationsimport ausdrücklich bestätigen.")
            yield call(
                "imports.care.legacy.apply",
                bundle=bundle,
                proof=info["proof"],
                revision=info["revision"],
                confirm=True,
            )
            return
        if not (args.command or args.pipeline or args.cleanup or args.clients or args.review or args.stage):
            return
    if args.missing_artists:
        yield from artist(call, args)
    elif args.command == "mapper":
        yield from mapper(call, args)
    elif args.command == "duplicates":
        if not args.paths and not args.confirm:
            yield call("cleanup_care_plus_beets25_duplicates")
            return
        ids = [int(x) for x in args.paths]
        if args.confirm and not (ids and args.preview_key and args.drop_copy in ids[1:]):
            raise ValueError("Gruppe, --preview-key und ältere Kopie mit --drop-copy angeben.")
        yield call(
            "cleanup_care_plus_beets25_prune_duplicates",
            ids=ids,
            proof=args.preview_key,
            album=args.drop_copy,
            confirm=args.confirm,
            delete_confirm=args.confirm,
        )
    elif args.command == "status":
        yield call("imports.care.status")
    elif args.command == "report":
        yield call("imports.care.results")
    elif args.command == "import":
        from imports24_cli import cmd_import

        if not args.paths:
            raise ValueError("Mindestens einen freigegebenen Importpfad angeben.")
        args.report = False
        yield from cmd_import(call, args)
    elif args.command == "resolve":
        from imports24_cli import cmd_resolve

        args.limit = 100
        yield from cmd_resolve(call, args)
    elif args.command == "reconcile":
        from imports24_cli import cmd_reconcile

        args.stored = False
        yield from cmd_reconcile(call, args)
    else:
        yield from maintenance(call, args, profile)


def serve(args):
    """Port of Importarr __main__._serve. Only expose the native protected
    music webhook, and send every request to the shared worker queue.
    """
    import http.server

    import admin_web

    host = args.host or os.getenv("MUSIC_WEBHOOK_HOST", "127.0.0.1")
    port = args.port if args.port is not None else int(os.getenv("MUSIC_WEBHOOK_PORT") or "8323")
    directory = Path(os.getenv("ADMIN_STATE_DIR", "/admin-state"))
    key = os.getenv("MUSIC_WEBHOOK_KEY_FILE")
    if (
        not os.getenv("BA22_ROOT")
        or not (directory / "web-auth" / "credentials.json").is_file()
        or not key
        or len(admin_web.private_read(Path(key), 4096).strip()) < 32
    ):
        raise ValueError(
            "Bestehendes Benutzerkonto, Modulbetrieb und geschützte Schlüsseldatei erforderlich."
        )
    if not 1024 <= port <= 65535 or port == int(os.getenv("ADMIN_PORT", "8790")):
        raise ValueError("Einen freien Port von 1024 bis 65535 wählen.")
    if args.confirm or args.dry_run or args.config or args.output or args.interactive or args.paths:
        raise ValueError("Webhookserver ohne Bearbeitungs- und Exportoptionen starten.")
    allowed = admin_web.allowed_hosts(os.getenv("ADMIN_ALLOWED_HOSTS", "127.0.0.1,localhost"))
    auth = admin_web.Auth(str(directory))
    if not auth.initialized:
        raise ValueError("Administrationskonto nicht eingerichtet.")
    with http.server.ThreadingHTTPServer((host, port), admin_web.AdminHandler) as server:
        server.webhook_only25 = True
        server.allowed = allowed
        server.operations = Operations()
        server.auth = auth
        server.cookie_secure = os.getenv("ADMIN_COOKIE_SECURE", "0") == "1"
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


def main(argv=None, call=None):
    args = arguments(argv)
    try:
        if args.command in ("serve", "webhook"):
            return serve(args)
        if args.port is not None or args.host:
            raise ValueError("Host und Port sind nur beim Webhookserver anwendbar.")
        env = {**(legacy.envfile(args.env_file) if args.env_file else {}), **os.environ}
        if args.update_config or args.move_secrets:
            if not args.config or not args.confirm:
                raise ValueError("Für lokale Dateiänderungen --config und --confirm angeben")
            result = legacy.update(args.config, args.move_secrets, args.update_config)
            output([dict(changed=result)], args.output, args.quiet)
            return 0
        if args.dry_run or env.get("DRY_RUN", "").lower() in ("1", "true", "yes", "on"):
            args.confirm = False
        level = args.log_level or env.get("LOG_LEVEL", "INFO").upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ValueError("Ungültige Protokollstufe.")
        logger = logging.getLogger("imports25")
        logger.setLevel(level)
        if not logger.handlers:
            logger.addHandler(logging.StreamHandler())
        logger.propagate = False
        call = call or client(Operations(), args.timeout)
        loop = args.serve
        if loop and (args.output or args.interactive or args.config or args.confirm):
            raise ValueError(
                "CLI-Dauerbetrieb nur als Vorschau ohne Eingabe oder Export. Produktive Läufe im Zeitplan freigeben."
            )
        while True:
            if not args.quiet:
                logger.info("Importlauf wird geprüft · %s", args.command or "Ordner und Warteschlange")
                logger.debug(
                    "Trockenlauf %s · parallele Prüfungen %s", not args.confirm, args.workers or "Profil"
                )
            output(invoke(call, args), args.output, args.quiet)
            if not loop:
                break
            time.sleep(args.interval)
        return 0
    except (OSError, ValueError, TypeError) as exc:
        print(
            str(exc) if isinstance(exc, ValueError) else "Konfiguration oder Bericht prüfen.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
