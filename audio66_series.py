"""Conservative discrepancies in an existing Listenarr snapshot, without media I/O."""
import re
from collections import defaultdict
from pathlib import PurePosixPath

from series22_rules import NUMBER, plan, prior_decision, lookup
from series_listenarr import Defer

EXPLICIT = re.compile(r'\b(?:Folge[n]?|Episode)\s*[:.#-]?\s*(\d{1,6}(?:\s*[-–]\s*\d{1,6})?)(?!\d|[.,]\d)', re.I)
FOLDER = re.compile(r'(?:^| - )(\d{1,6}(?:[-–]\d{1,6})?) - ')


def interval(value):
    m = NUMBER.fullmatch(str(value).strip())
    if not m or m[2]:
        return None
    low, high = int(m[1]), int(m[3] or m[1])
    return (low, high) if 0 < low <= high else None


def label(pair):
    return str(pair[0]) if pair[0] == pair[1] else f'{pair[0]}–{pair[1]}'


def exception(row, config):
    decision = prior_decision(row)
    if not decision:
        return None
    book = row['book']
    if (str(book.get('id')) != str(row['id']) or book.get('title', '')[:250] != row.get('title')
            or book.get('series', '')[:250] != row.get('series')
            or decision.get('mode') not in ('keep', 'assign', 'special', 'unnumbered')):
        raise Defer('Ausnahme erneut prüfen')
    # Both pre-move and post-move snapshots are allowed if the same plan
    # recognises the source. Never invoke a media client in the numbering view.
    if not row.get('source') or row['source'] not in (book.get('basePath'), row.get('target')):
        raise Defer('Pfad geändert')
    target = plan(dict(book, basePath=row['source']), config, decision)
    if row.get('target') and row['target'] != str(target):
        raise Defer('Ziel geändert')
    return decision


def findings(rows, config=None):
    config = config or {}
    groups = defaultdict(list)
    for row in (rows.values() if hasattr(rows, "values") else rows):
        book = row.get('book') or {}
        if not str(row.get('id', '')).isdigit() or not row.get('series'):
            continue
        members = book.get('seriesMemberships')
        primary = [m for m in members if isinstance(m, dict) and m.get('isPrimary') is True] if isinstance(members, list) else []
        member = primary[0] if len(primary) == 1 else {}
        invalid = False
        try:
            decision = exception(row, config) or {}
            rule = lookup(book, config.get('rules', [])) if decision and decision['mode'] != 'keep' else {}
        except (Defer, KeyError, ValueError, TypeError):
            decision, rule, invalid = {}, {}, True
        mode = decision.get('mode')
        season = str(decision.get('season') or book.get('seasonNumber') or book.get('season') or rule.get('season') or '')
        edition = str(decision.get('edition') or rule.get('edition') or book.get('edition') or '')
        name = row['series']
        group = (name.casefold(), str(member.get('seriesAsin') or book.get('seriesAsin') or ''), season, edition)
        display = ' · '.join(v for v in (name, 'Staffel ' + season if season else '', edition) if v)
        title = row.get('title') or ''
        folder = PurePosixPath(row.get('source') or '/').name
        if row.get('fileCount') == 0:
            yield dict(series=display, title=title, code='series_empty', reason='Im Katalog ohne Datei')
        if invalid:
            yield dict(series=display, title=title, code='series_conflict',
                       reason='Gespeicherte Ausnahme passt nicht mehr zu Ausgabe, Folge oder Pfad.')
            continue
        if mode in ('special', 'unnumbered'):
            continue
        if mode == 'assign':
            position = interval(decision.get('number'))
            if position:
                groups[group].append((position, title, display))
            continue
        field = interval(book.get('seriesNumber'))
        relation = interval(member.get('seriesNumber'))
        values = {'Katalog': field, 'Reihe': relation}
        for source, match in [('Titel', EXPLICIT.search(title)), ('Ordner', EXPLICIT.search(folder) or FOLDER.search(folder))]:
            if match and not (source == 'Ordner' and mode == 'keep'):
                values[source] = interval(match[1])
        valid = {k: v for k, v in values.items() if v}
        if len(set(valid.values())) > 1:
            yield dict(series=display, title=title, code='series_conflict', reason='Nummern widersprechen sich · ' +
                       ' · '.join(k + ' ' + label(v) for k, v in valid.items()))
        if not (field or relation) or (field and relation and field != relation):
            continue
        if not re.search(r'\b(?:Sonderfolge|Special)\b', title, re.I):
            groups[group].append((field or relation, title, display))
    for entries in groups.values():
        end = 0
        for (start, stop), title, name in sorted(entries):
            if end and start > end + 1:
                yield dict(series=name, title=label((end + 1, start - 1)), code='series_gap', reason='Lücke zwischen Katalogfolgen')
            if start <= end:
                yield dict(series=name, title=title, code='series_duplicate', reason='Mehrfach belegte Nummer · ' + label((start, min(stop, end))))
            end = max(end, stop)
