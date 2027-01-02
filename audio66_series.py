"""Conservative discrepancies in an existing Listenarr snapshot, without media I/O."""
import re
from collections import defaultdict
from pathlib import PurePosixPath

from series22_rules import NUMBER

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


def findings(rows):
    groups = defaultdict(list)
    for row in rows.values():
        book = row.get('book') or {}
        if not str(row.get('id', '')).isdigit() or not row.get('series'):
            continue
        members = book.get('seriesMemberships')
        primary = [m for m in members if isinstance(m, dict) and m.get('isPrimary') is True] if isinstance(members, list) else []
        member = primary[0] if len(primary) == 1 else {}
        season = str(book.get('seasonNumber') or book.get('season') or '')
        edition = str(book.get('edition') or '')
        name = row['series']
        group = (name.casefold(), str(member.get('seriesAsin') or book.get('seriesAsin') or ''), season, edition)
        display = ' · '.join(v for v in (name, 'Staffel ' + season if season else '', edition) if v)
        title = row.get('title') or ''
        folder = PurePosixPath(row.get('source') or '/').name
        field = interval(book.get('seriesNumber'))
        relation = interval(member.get('seriesNumber'))
        values = {'Katalog': field, 'Reihe': relation}
        for source, match in [('Titel', EXPLICIT.search(title)), ('Ordner', EXPLICIT.search(folder) or FOLDER.search(folder))]:
            if match:
                values[source] = interval(match[1])
        valid = {k: v for k, v in values.items() if v}
        if len(set(valid.values())) > 1:
            yield dict(series=display, title=title, reason='Nummern widersprechen sich · ' +
                       ' · '.join(k + ' ' + label(v) for k, v in valid.items()))
        if row.get('fileCount') == 0:
            yield dict(series=display, title=title, reason='Im Katalog ohne Datei')
        if not (field or relation) or (field and relation and field != relation):
            continue
        if not re.search(r'\b(?:Sonderfolge|Special)\b', title, re.I):
            groups[group].append((field or relation, title, display))
    for entries in groups.values():
        end = 0
        for (start, stop), title, name in sorted(entries):
            if end and start > end + 1:
                yield dict(series=name, title=label((end + 1, start - 1)), reason='Lücke zwischen Katalogfolgen')
            if start <= end:
                yield dict(series=name, title=title, reason='Mehrfach belegte Nummer · ' + label((start, min(stop, end))))
            end = max(end, stop)
