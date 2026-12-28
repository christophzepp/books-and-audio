"""Interactive Beets console, also usable in the container via a local TTY.

Beets-Flask docs/configuration.md and terminal.tsx (MIT). Never dispatch
command strings to a shell. Only predeclared Beets library tasks may run.
"""
import json
import os
from pathlib import Path
import re
import shlex
import sys

import care32_inline as inline
from music_audio import Review

HELP = {
    "help": "help [Befehl] · alle Befehle oder Einzelhilfe",
    "version": "version · installierte Beets-Version",
    "stats": "stats · Anzahl, Speicher und Laufzeit im Katalog",
    "list": "list [-a] [--page 1] [-f '$artist - $title'] [artist:Name] [year:2023..] · 50 Treffer pro Seite",
    "fields": "fields [Suchtext] · verfügbare Felder und Inline-Funktionen",
    "inline": "inline album ID 'sum(i.track for i in items)' oder inline item ID 'title.upper()' · nur anzeigen",
    "artist": "artist Name · Statistik und Alben eines Interpreten",
    "duplicates": "duplicates [Seite] · gleiche Titel mit Interpret, Album und Position",
    "formats": "formats · Audioformate und Abtastraten im Katalog",
    "config": "config · aktive Freigaben für Abgleich und Ignoriermuster",
    "plugins": "plugins · freigegebene Beets-Erweiterungen im Medienfenster der GUI",
    "pwd": "pwd · aktuellen Eingang anzeigen",
    "cd": "cd Uploads · einen benannten Eingang wählen",
    "inbox": "inbox · vorhandene Eingänge und Dateien mit Kennungen",
    "import": "import ID [ID …] · geprüfte Uploads eines Albums vorlegen, in der GUI bestätigen",
}
ALIASES = {"ls": "list", "dup": "duplicates", "ver": "version", "?": "help", "-h": "help", "--help": "help"}
COLUMNS = set(inline.FIELDS) | {"id", "album_id", "added"}
FORMAT = re.compile(r"\$(?:\{([a-z_]+)\}|([a-z_]+))")


def number(text):
    if not re.fullmatch(r"[1-9][0-9]{0,4}", text) or int(text) > 20001:
        raise Review("Seite von 1 bis 20001 wählen")
    return int(text)


def listing(db, ctx, c, params):
    import care25_library as lib

    albums = False
    terms, template, page = [], "", 1
    args = iter(params)
    for term in args:
        if term in ("-a", "--album"):
            albums = True
        elif term in ("-f", "--format"):
            template = next(args, "")
            if not template or len(template) > 160 or "$" in FORMAT.sub("", template):
                raise Review("Format mit $feld oder \u0024{feld} angeben")
            if any((a or b) not in COLUMNS for a, b in FORMAT.findall(template)):
                raise Review("Nur angezeigte Beets-Felder verwenden")
        elif term == "--page":
            page = number(next(args, ""))
        else:
            if term.startswith(("-", "!", ":", "+")) or "$" in term:
                raise Review("Unbekannter Schalter oder Filter")
            if ":" in term and term.split(":", 1)[0] not in COLUMNS:
                raise Review("Nur Katalogfelder abfragen")
            terms.append(term)
    result = lib.query(db, ctx, c, dict(q=shlex.join(terms), albums=albums, offset=(page-1)*50,
                                         console=True))
    out = []
    for record in result["rows"]:
        row = inline.projected(record)
        row.update({name: record.get(name, "") for name in ("id", "album_id", "added")})
        if template:
            def render(m):
                return str(row[m[1] or m[2]])
            out.append(FORMAT.sub(render, template)[:1000])
        else:
            out.append({k: row[k] for k in ("id", "artist", "title", "album", "albumartist",
                                            "year", "track", "disc", "format", "length") if row[k]})
    return dict(rows=out, page=page, more=result["more"], version=result.get("version"))


def execute(db, ctx, c, p, *, local=False):
    import care25_library as lib

    if c.get("console") is not True:
        raise Review("Beets-Konsole ist ausgeschaltet")
    line = p.get("line", "")
    if (type(line) is not str or len(line) > 700 or not line.isprintable() and line
            or any(t in line for t in ("|", ";", "&", ">", "<", "\x60", "$(", "\\"))):
        raise Review("Nur einen Beets-Befehl ohne Shell-Operatoren eingeben")
    try:
        argv = shlex.split(line)
    except ValueError:
        raise Review("Anführungszeichen prüfen") from None
    if argv and argv[0] == "beet":
        argv.pop(0)
    verb = argv.pop(0) if argv else "help"
    verb = ALIASES.get(verb, verb)
    if argv == ["--help"]:
        verb, argv = "help", [verb]
    if verb == "help" and len(argv) <= 1:
        key = ALIASES.get(argv[0], argv[0]) if argv else ""
        if key and key not in HELP:
            raise Review("Befehl nicht verfügbar")
        return {"commands": [HELP[key]] if key else list(HELP.values())}
    if verb == "list":
        return listing(db, ctx, c, argv)
    if verb == "inline":
        if (len(argv) != 3 or argv[0] not in ("item", "album")
                or not re.fullmatch(r"[1-9][0-9]{0,14}", argv[1])):
            raise Review(HELP["inline"])
        scope, key, expression = argv
        inline.parse(expression)
        state = lib.run(ctx, c, "inline_snapshot", key=int(key), album=scope == "album")
        if state.get("missing"):
            raise Review("Kennung im Katalog nicht gefunden")
        if state.get("overflow"):
            raise Review("Höchstens 80 Titel für eine Albumvorlage")
        items = [inline.projected(record) for record in state["items"]]
        result = inline.evaluate(expression, inline.projected(state["row"]), items)
        return dict(scope=scope, id=int(key), value=result)
    if verb == "fields" and len(argv) <= 1:
        search = argv[0].lower() if argv else ""
        return {"fields": sorted(k for k in COLUMNS if search in k), "editable": inline.TARGETS,
                "methods": sorted(inline.METHODS), "functions": sorted(inline.FUNCTIONS)}
    if verb == "artist" and argv:
        return lib.handle(db, ctx, "artist", {"name": " ".join(argv)})
    if verb == "duplicates" and len(argv) <= 1:
        page = number(argv[0]) if argv else 1
        return dict(lib.run(ctx, c, "duplicates", offset=(page-1)*50), page=page)
    if verb in ("stats", "formats", "plugins", "version", "config") and not argv:
        if verb == "version":
            return {"version": lib.run(ctx, c, "stats")["version"]}
        if verb == "config":
            return lib.config(ctx, c)
        if verb == "plugins":
            return lib.handle(db, ctx, "plugins", {})
        return lib.run(ctx, c, verb)
    if verb in ("pwd", "inbox", "cd") and (verb == "cd" and argv or verb != "cd" and not argv):
        folders = lib.inbox.snapshot(db)["folders"]
        name = lib.inbox.folder(" ".join(argv) if verb == "cd" else p.get("cwd") or c["start"])
        if name not in folders:
            raise Review("Eingang ist nicht vorhanden")
        if verb == "pwd":
            return {"cwd": name}
        return dict(cwd=name, folders=list(folders), rows=folders[name].get("rows", []))
    if verb == "import" and argv:
        if any(not re.fullmatch("[a-f0-9]{32}", key) for key in argv):
            raise Review("Nur interne Dateikennungen aus inbox verwenden")
        if p.get("confirm") is True:
            if local:
                raise Review("Import nur in der Oberfläche bestätigen")
            return lib.ingest(db, ctx, c, dict(ids=argv, proof=p.get("proof"), confirm=True))
        return lib.build(db, ctx, c, dict(ids=argv))[1]
    raise Review("Befehl nicht verfügbar. help zeigt die unterstützten Beets-Befehle.")


def interactive(ctx):
    """Local operator, inherited container UID, no listener, no host utility subprocess."""
    import music22
    import care25_library as lib

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise Review("Ein interaktives Terminal ist erforderlich")
    cwd = ""
    print("Books & Audio · Beets · help für Hilfe, exit beendet die Sitzung.")
    while True:
        try:
            line = input("beet > ").strip()
            if line in ("exit", "quit"):
                return
            with music22.database(ctx) as db:
                result = execute(db, ctx, lib.profile(db), dict(line=line, cwd=cwd), local=True)
            cwd = result.get("cwd", cwd)
            print(json.dumps(result, indent=2, ensure_ascii=False))
        except (KeyboardInterrupt, EOFError):
            return
        except (OSError, ValueError, RuntimeError) as error:
            print(str(error) if isinstance(error, Review) else "Bibliothek und Freigabe prüfen.")


if __name__ == "__main__":
    try:
        interactive(dict(root=Path(os.environ.get("BA22_ROOT", "/admin-state/automation22")),
                         media_allowed=lambda: False))
    except Review as error:
        raise SystemExit(str(error)) from None

