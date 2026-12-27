"""CLI for the Books & Audio worker. Adapted from Lidarr AI Import cli.py.

Run inside the existing container. Commands use Operations, the same queue,
locks, policy and media windows as the GUI. No second standalone daemon.
"""

import argparse
import json
import os
import sys
import time

from operations22 import Operations


def client(ops, timeout):
    def call(action, **p):
        token = ops.submit("music22", action, p)
        deadline = time.monotonic() + timeout
        while True:
            result = ops.poll(token)
            state = result["state"]
            if state == "done":
                return result["result"]
            if state not in ("running", "queued"):
                raise ValueError(
                    (result.get("result") or {}).get("error") or "Ergebnis unklar. Auftragsverlauf prüfen."
                )
            if time.monotonic() >= deadline:
                raise ValueError(
                    "Antwort ausstehend. Auftrag läuft ggf. weiter. Verlauf prüfen, bevor du erneut startest."
                )
            time.sleep(0.25)

    return call


def cmd_resolve(call, args):
    seen = set()
    page = 1
    while True:
        candidates = call("imports.sources", page=page)
        for job in candidates["jobs"]:
            if job["id"] in seen or args.target and args.target.casefold() not in job["title"].casefold():
                continue
            seen.add(job["id"])
            report = call("helpers.agent", id=job["id"], ai=args.ai)
            report.get("proposal", {}).pop("ticket", None)
            yield dict(title=job["title"], **report)
            if len(seen) >= args.limit:
                return
        if page * 4 >= candidates["total"]:
            return
        page += 1


def cmd_reconcile(call, args):
    result = call("imports.gaps")
    if not args.stored:
        if result.get("revision") and not result.get("finished"):
            raise ValueError("Ein Lückenlauf ist bereits aktiv. Mit --stored den Zwischenstand abrufen.")
        result = call("imports.gaps.start")
        while not result.get("finished"):
            result = call("imports.gaps.next", revision=result["revision"])
    if result.get("errors"):
        if any(type(artist) is not int for artist in result["errors"]):
            raise ValueError("Wunschliste unvollständig. Bitte neuen Lauf starten.")
        yield dict(incomplete=True,failed_artists=result["errors"],completed=result.get("completed",0))
    if not result.get("revision"):
        raise ValueError("Es liegt noch kein Lückenbericht vor.")
    total = result["total"]
    for page in range(1, (total + 24) // 25 + 1):
        if page > 1:
            result = call("imports.gaps", page=page, revision=result["revision"])
            if result["total"] != total:
                raise ValueError("Der Bericht wurde während des Exports geändert.")
        yield from result["items"]


def cmd_pipeline(call, args):
    state = call("imports.runs.status")
    if args.report:
        yield call("imports.runs.report", id=args.report)
        return
    if args.review:
        offset = 0
        while True:
            page = call("helpers.state", offset=offset)
            yield from [j for j in page["jobs"] if j["timer"]]
            if not page["more"]:
                break
            offset += 100
        return
    params = dict(revision=state["revision"], dry=not args.confirm, confirm=args.confirm)
    if args.target:
        params["target"] = args.target
    yield call("imports.runs.start", **params)["current"]


def cmd_import(call, args):
    """Importarr import_paths for pre-approved profiles. Validate all roots first."""
    profiles = call("batch_list")["inputs"]
    roots = {
        entry["folder"]: name
        for name, entry in profiles.items()
        if entry.get("enabled") and entry.get("kind") in ("takeout", "mixed", "fallback")
    }
    paths = list(dict.fromkeys(args.paths))
    if any(path not in roots for path in paths):
        raise ValueError("Nur freigegebene Ordner aktiver Takeout-, Misch- oder Ersatzeingänge auswählen.")
    for path in paths:
        name = roots[path]
        if args.report:
            yield call("batch_report", name=name)
        else:
            result = call("batch_scan", name=name, preview=not args.confirm)
            yield dict(name=name, path=path, preview=not args.confirm, **result)


def cmd_clients(call, args):
    for profile in call("profiles")["profiles"]:
        if not args.target or profile["name"] == args.target:
            yield dict(name=profile["name"], **call("inspect", name=profile["name"]))


def output(rows, target, quiet):
    if target:
        # Never overwrite existing files or follow a destination symlink.
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("[\n")
            for n, row in enumerate(rows):
                if n:
                    f.write(",\n")
                json.dump(row, f, ensure_ascii=False, indent=2, default=str)
            f.write("\n]\n")
    else:
        for row in rows:
            if not quiet:
                print(json.dumps(row, ensure_ascii=False))


def main(argv=None, call=None):
    parser = argparse.ArgumentParser(prog="python imports24_cli.py")
    parser.add_argument("--timeout", type=int, default=200)
    sub = parser.add_subparsers(dest="command", required=True)
    resolve = sub.add_parser("resolve", help="Fehlgeschlagene Downloadzuordnungen einmal prüfen")
    resolve.add_argument("--target", help="Titelfilter")
    resolve.add_argument(
        "--ai", action="store_true", help="Freigegebene KI-Aufgabe music.importarr verwenden"
    )
    resolve.add_argument("--limit", type=int, default=25)
    reconcile = sub.add_parser(
        "reconcile", help="Einmaliger Abgleich fehlender Titel mit dem eigenen Katalog"
    )
    reconcile.add_argument("--stored", action="store_true", help="Bestehenden Bericht lesen")
    pipeline = sub.add_parser("pipeline", help="Einen Lauf der Wiedervorlagen vormerken")
    group = pipeline.add_mutually_exclusive_group()
    group.add_argument("--review", action="store_true")
    group.add_argument("--report")
    group.add_argument(
        "--confirm", action="store_true", help="Produktiven Lauf mit getesteter Musikautomatik vormerken"
    )
    group.add_argument("--dry-run", action="store_true", help="Nur Vorschau (Standard)")
    pipeline.add_argument("--target", help="Titelfilter für diesen Lauf")
    stage = sub.add_parser("import", aliases=["stage"], help="Freigegebene Eingänge rekursiv prüfen")
    stage.add_argument("paths", nargs="+")
    mode = stage.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument(
        "--confirm", action="store_true", help="Neue Dateien im normalen Importablauf vormerken"
    )
    mode.add_argument("--dry-run", action="store_true", help="Nur Vorschau (Standard)")
    clients = sub.add_parser("clients", help="Clientzustand ohne Bereinigung prüfen")
    clients.add_argument("--target", help="Ein Clientprofil")
    for command in [resolve, reconcile, pipeline, stage, clients]:
        command.add_argument(
            "--json", "--output", dest="output", help="Bericht in einer neuen Datei speichern"
        )
        command.add_argument("--quiet", action="store_true", help="Konsolenausgabe unterdrücken")
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 3600 or not 1 <= getattr(args, "limit", 1) <= 250:
        parser.error("Ungültiges Limit.")
    handlers = {
        "resolve": cmd_resolve,
        "reconcile": cmd_reconcile,
        "pipeline": cmd_pipeline,
        "stage": cmd_import,
        "import": cmd_import,
        "clients": cmd_clients,
    }
    try:
        call = call or client(Operations(), args.timeout)
        rows = handlers[args.command](call, args)
        output(rows, args.output, args.quiet)
        return 0
    except (OSError, ValueError) as exc:
        print(f"Fehler beim Abruf oder Export: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
