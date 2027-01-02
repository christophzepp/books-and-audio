"""Pure radio-drama plans. Never stat a media path while editing rules."""
from collections import defaultdict
import hashlib
import json
from pathlib import PurePosixPath
import re
import unicodedata

from series_files import components
import series_listenarr as n

DEFAULT = '{Reihe}/[Staffel {Staffel:02}/]Folge {Nr:03} - {Titel}'
TOKEN = re.compile(r'{(Reihe|Titel|Jahr|Ausgabe|Format|Staffel|Nr)(?::0([1-6]))?}')
NUMBER = re.compile(r'([0-9]{1,6})(?:[.,]([0-9]{1,4}))?(?:\s*[-–+]\s*([0-9]{1,6}))?')
AUDIO = {'.mp3', '.flac', '.m4b', '.m4a', '.aac', '.ogg', '.wav', '.opus', '.wma'}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def clean(value, *, required=False):
    if (not isinstance(value, str) or len(value) > 250 or any(
            unicodedata.category(c) in {'Cc', 'Cf'} for c in value)):
        raise ValueError('Ungültiger Text.')
    value = unicodedata.normalize('NFC', value).strip()
    if required and not value:
        raise ValueError('Ein Wert fehlt.')
    return value


def safe_parts(value):
    parts = components(value)
    if any(len(part.encode()) > 255 or part != n.display_component(part) for part in parts):
        raise ValueError('Unzulässiger oder zu langer Ordnername.')
    return parts


def template(value):
    value = clean(value, required=True)
    literal = TOKEN.sub('', value)
    fields = [key for key, width in TOKEN.findall(value)]
    if (any(c in literal for c in '{}\\:<>"|?*') or not value.startswith('{Reihe}/')
            or any(fields.count(key) != 1 for key in ('Reihe', 'Titel', 'Nr'))
            or any(width and key not in ('Staffel', 'Nr') for key, width in TOKEN.findall(value))):
        raise ValueError('Vorlage mit {Reihe}/ beginnen und {Titel} und {Nr} je einmal verwenden.')
    rest = value[len('{Reihe}/'):]
    optional = re.match(r'^\[([^/\[\]]*\{Staffel(?::0[1-6])?\}[^/\[\]]*/)]', rest)
    if optional:
        rest = rest[len(optional[0]):]
    if (any(c in rest for c in '[]/') or '{Staffel' in rest
            or '{Titel}' not in rest or '{Nr' not in rest):
        raise ValueError('Die optionale Staffel als [Staffel {Staffel:02}/] einfügen.')
    safe_parts(TOKEN.sub('X', rest))
    return value


def rule(value):
    if not isinstance(value, dict):
        raise ValueError('Ungültige Reihenregel.')
    result = {k: clean(value.get(k, ''), required=k == 'name')
              for k in ('name', 'id', 'folder', 'edition', 'season', 'template')}
    if result['template']:
        template(result['template'])
    if result['folder'] and len(safe_parts(result['folder'])) != 1:
        raise ValueError('Sonderpfad muss genau ein Reihenordner sein.')
    if result['season'] and not re.fullmatch('[0-9]{1,4}', result['season']):
        raise ValueError('Staffel als Zahl eingeben.')
    aliases = value.get('aliases', [])
    if not isinstance(aliases, list) or len(aliases) > 100:
        raise ValueError('Aliasliste prüfen.')
    result['aliases'] = [clean(a, required=True) for a in aliases]
    return result


def lookup(book, rules):
    name = n.identity(book['series'])
    series_id = str(n.primary_series_asin(book) or '')
    if book.get('seriesAsin') and str(book['seriesAsin']) != series_id:
        raise n.Defer('Widersprüchliche Serien-IDs')
    matches = [r for r in rules if (r['id'] and series_id == r['id']) or
               name in map(n.identity, [r['name'], *r['aliases']])]
    exact = [r for r in matches if r['id'] and r['id'] == series_id]
    if exact:
        matches = exact
    if len(matches) > 1 or (matches and series_id and matches[0]['id'] and matches[0]['id'] != series_id):
        raise n.Defer('Reihenregel und Serien-ID sind nicht eindeutig')
    return matches[0] if matches else {}


def number(value, width):
    m = NUMBER.fullmatch(str(value if value is not None else '').strip())
    if not m or (m[3] and (m[2] or int(m[3]) <= int(m[1]))):
        raise n.Defer('Folgenposition ungeklärt')
    token = str(int(m[1])).zfill(width)
    fraction = (m[2] or '').rstrip('0')
    if fraction:
        token += '.' + fraction
    if m[3]:
        token += '-' + str(int(m[3])).zfill(width)
    return token


def placement(book, config, override):
    """Canonical grouping shared by the folder plan and numbering diagnostics."""
    r = lookup(book, config.get('rules', [])) if override.get('mode') != 'keep' else {}
    name = r.get('folder') or r.get('name') or book.get('series')
    season = override.get('season', book.get('seasonNumber'))
    if season in (None, ''):
        season = book.get('season')
    if season in (None, ''):
        season = r.get('season')
    if season not in ('', None) and not re.fullmatch('[0-9]{1,4}', str(season)):
        raise n.Defer('Staffel ungeklärt')
    season = '' if season in (None, '') else str(int(season))
    edition = override.get('edition') or r.get('edition') or book.get('edition')
    return r, name, season, edition


def render(book, config, override=None):
    """The same function drives preview, intake, catalogue reservations and execution."""
    override = override or {}
    r, name, season, edition = placement(book, config, override)
    text = template(r.get('template') or config.get('template', DEFAULT))
    if not name or not book.get('title'):
        raise n.Defer('Reihe oder Titel fehlt')
    text = re.sub(r'\[([^\[\]]*)\]', lambda m: m[1] if season else '', text)
    fields = {'Reihe': name, 'Titel': book['title'], 'Staffel': season,
              'Jahr': book.get('year') or book.get('releaseYear'),
              'Ausgabe': edition, 'Format': book.get('format')}
    if override.get('mode') in ('special', 'unnumbered'):
        special = 'Sonderfolge' if override['mode'] == 'special' else 'Ohne Folgennummer'
        text = re.sub(r'(?:Folge\s+)?{Nr(?::0[1-6])?}', special, text, flags=re.I)
    elif not override and (book.get('asin') in n.SPECIAL_ASINS or re.search(
            r'\b(?:sonderfolge|special)\b', str(book.get('title')), flags=re.I)):
        raise n.Defer('Sonderfolge manuell bestätigen')

    def replace(token):
        key, width = token[1], int(token[2] or 1)
        if key == 'Nr':
            return number(override.get('number', book.get('seriesNumber')), width)
        value = fields[key]
        if value in ('', None):
            raise n.Defer('Metadatum für Vorlage fehlt: ' + key)
        if key == 'Staffel':
            return str(int(value)).zfill(width)
        return n.display_component(value)

    target = TOKEN.sub(replace, text)
    if edition and '{Ausgabe}' not in text and (override.get('edition') or r.get('edition')):
        target += ' (' + n.display_component(edition) + ')'
    if len(safe_parts(target)) not in (2, 3):
        raise n.Defer('Unerwartete Verzeichnistiefe')
    return n.ROOT / target


def _legacy_binding(book):
    return digest([book.get(k) for k in ('id', 'asin', 'series', 'seriesAsin', 'title', 'seriesMemberships')])


def binding(book):
    # A decision belongs to an edition, not just its Listenarr id. The path
    # itself is allowed to change to its confirmed target and is checked in plan.
    old = _legacy_binding(book)
    if not str(book.get('id', '')).isdigit():
        return old
    return digest([old, *[book.get(k) for k in ('edition', 'season', 'seasonNumber',
                                                'seriesNumber', 'year', 'releaseYear', 'format', 'subtitle')]])


def prior_decision(row):
    # Upgrade only against the *stored* pre-refresh book, never the incoming one.
    decision = row.get('decision')
    book = row.get('book') or {}
    if decision and book and decision.get('identity') == _legacy_binding(book):
        return dict(decision, identity=binding(book))
    return decision


def _catalogue_titles(book, folder, position):
    """Only remove a repeated series label and a *confirmed* episode number."""
    title = book['title'].strip()
    names = {folder, book['series'].strip(), folder.replace(' und ', ' & '),
             folder.replace(' - ', ', '), folder.replace(' – ', ', ')}
    for member in book.get('seriesMemberships') or []:
        if (member.get('isPrimary') is False and member.get('seriesName')
                and member.get('seriesNumber') == book.get('seriesNumber')):
            names.add(member['seriesName'])
    titles = {title, title.replace('"', '')}
    # Main franchise before the actual series, e.g. "Marke, Reihe, Folge 7: Titel".
    if title.partition(', ')[2].startswith(folder + ', Folge '):
        titles.add(title.partition(', ')[2])
    if title.startswith(folder + ', ') and ', Folge ' in title:
        titles.add('Folge ' + title.partition(', Folge ')[2])
    if ' - ' in folder and title.startswith(folder.partition(' - ')[0] + ' - '):
        titles.add(title.partition(' - ')[2])
    for candidate in tuple(titles):
        for name in names:
            if candidate.startswith(name + ' Adventskalender. '):
                titles.add('Adventskalender - ' + candidate[len(name + ' Adventskalender. '):])
            for separator in (', ', ' - ', ': ', ' und ', ' '):
                prefix = name + separator
                if candidate.startswith(prefix):
                    tail = candidate[len(prefix):]
                    if separator != ' ' or re.match(r'(?:Folge |Volume )?[0-9]+(?:[: ]|$)', tail):
                        titles.add(tail)
    if position and position.isdigit():
        titles.add(title.removesuffix(f' ({folder} {int(position)})'))
    for text in tuple(titles):
        match = re.fullmatch(r'(?:Folge\s+)?([0-9]{1,6})\s*[:-]\s+(.+)', text, re.I)
        if match:
            if number(match[1], 3) != position:
                return set()
            titles.add(match[2])
    return {n.identity(n.display_component(text)) for text in titles if text.strip()} - {'unknown'}


def _second_edition(book, source, config, peers):
    """A distinct, independently matched first edition must occupy the plain path."""
    plain = str(source).removesuffix(' (Zweitausgabe)')
    peer = (peers or {}).get(plain)
    return (peer and peer.get('asin') and peer['asin'] != book.get('asin') and book.get('asin')
            and peer.get('series') == book['series']
            and peer.get('seriesNumber') == book.get('seriesNumber')
            and n.primary_series_asin(peer) == n.primary_series_asin(book)
            and existing_layout(peer, config))


def _collection(book, values, label, title):
    """A box needs both its own index and the exact episode interval in its title."""
    text = book['title'].removeprefix(book['series'] + ' ')
    patterns = ((r'([0-9]+)\. Box \(Folgen ([0-9]+-[0-9]+)\)', 'Box'),
                (r'([0-9]+)\./3er Box- Folgen ([0-9]+-[0-9]+)', 'Dreierbox'),
                (r'3er Detektivbox ([0-9]+)\. Folgen ([0-9]+-[0-9]+)', 'Detektivbox'))
    for pattern, kind in patterns:
        match = re.fullmatch(pattern, text)
        if match:
            position = number(match[2], 3)
            return (all(number(value, 3) == position for value in values)
                    and label.replace('–', '-') == position
                    and title == f'{match[1]}. {kind} (Eigene Zusammenstellung)')
    return False


def existing_layout(book, config, override=None, *, peers=None):
    """Recognise a catalogue path in place. Never use its contents to plan a move.

    The folder supplies no missing metadata. In particular a numeric directory
    alone is not evidence for a number, nor is 'Sonderfolge' evidence of a special.
    """
    if (override or config.get('template', DEFAULT) != DEFAULT
            or any(not isinstance(book.get(k), str) or not book[k].strip() for k in ('series', 'title'))
            or any(book.get(k) not in ('', None) for k in ('season', 'seasonNumber', 'edition'))):
        return None
    source = n.exact_path(book.get('basePath'))
    if source.parent.parent != n.ROOT or not source.name.startswith(source.parent.name + ' - '):
        return None
    if lookup(book, config.get('rules', [])):
        return None
    safe_parts(str(source.relative_to(n.ROOT)))
    folder = source.parent.name
    label, sep, title = source.name[len(folder) + 3:].partition(' - ')
    if not sep or not title:
        return None
    series = book['series'].strip()
    members = book.get('seriesMemberships') or []
    primary = [m for m in members if m.get('isPrimary', True)]
    if members and (len(primary) != 1 or n.identity(primary[0].get('seriesName')) != n.identity(series)):
        return None
    member = primary[0] if primary else {}
    identified = book.get('asin') and member.get('seriesAsin') and member.get('isPrimary') is True
    if (book.get('seriesNumber') in (None, '') and member.get('seriesNumber') not in (None, '')
            and (not member.get('seriesAsin') or member.get('isPrimary') is not True)):
        return None
    values = {str(v).strip() for v in (book.get('seriesNumber'), member.get('seriesNumber'))
              if v not in (None, '')}
    special = book.get('asin') in n.SPECIAL_ASINS or re.search(
        r'\b(?:sonderfolge|special)\b', book['title'], re.I)
    position = None
    expected = n.display_component(re.sub(r'(?<!\S)\?\?\?(?= |$)', 'Fragezeichen', series))
    if expected == 'Unknown':
        return None
    if identified:
        if folder == expected and not special and title.endswith(' (Eigene Zusammenstellung)'):
            if _collection(book, values, label, title):
                return source, None
        # These labels stay on the original path. No new edition, language
        # or compilation is inferred for an import or a destination.
        if folder in (expected + ' (Lesungen)', expected + ' (Neuausgabe)'):
            expected = folder
        if series.startswith(folder + ', ') and any(
                m.get('isPrimary') is False and m.get('seriesAsin')
                and m.get('seriesName') == series[len(folder) + 2:] for m in members):
            expected = folder
        if title.endswith(' (Zweitausgabe)') and _second_edition(book, source, config, peers):
            title = title.removesuffix(' (Zweitausgabe)')
        if ' / ' in book['title']:
            title = title.removesuffix(' (Deutsch-Englisch)')
        if not values and label == 'Ohne Folgennummer':
            title = title.removesuffix(' (Eigene Zusammenstellung)')
    if values and all(NUMBER.fullmatch(v) for v in values):
        positions = {number(v, 3) for v in values}
        if special or positions != {label.replace('–', '-')}:
            return None
        position = positions.pop()
    elif not values:
        if special or (identified and label == 'Sonderfolge' and 'Adventskalender' in book['title']):
            if label != 'Sonderfolge':
                return None
        elif label != 'Ohne Folgennummer' or not identified:
            return None
    elif (len(values) == 1 and member.get('seriesAsin') and member.get('isPrimary') is True
          and member.get('seriesNumber') == book.get('seriesNumber')):
        kind = next(iter(values))
        subseries = re.fullmatch(r'(.+) ([0-9]{1,6})', kind)
        xmas = re.fullmatch(r'XMAS ([0-9]{1,6})', kind)
        if identified and label == 'Ohne Folgennummer' and re.fullmatch(r'Die komplette Staffel [0-9]+', kind):
            if kind not in book['title']:
                return None
        elif identified and label == 'Ohne Folgennummer' and re.fullmatch(r'Ultimative Sammlung , Volume [0-9]+', kind):
            volume = kind.replace(' , ', ' ')
            if title != series + ', ' + volume:
                return None
            if book['title'] == series:
                title = series
        elif kind == 'Minifälle' and label == 'Sonderfolge':
            if not book['title'].startswith('Mini-Fall'):
                title = title.removeprefix('Mini-Fall - ')
        elif kind == 'Minifälle' and identified and (mini := re.search(r'\(Mini-Fall ([0-9]+)\)$', book['title'])):
            if label != number(mini[1], 3):
                return None
        elif label != 'Sonderfolge':
            if (not subseries or special or label != number(subseries[2], 3)
                    or folder not in {expected + sep + subseries[1] for sep in (' - ', ' – ')}):
                return None
            expected, position = folder, label
        elif xmas:
            prefix = 'XMAS ' + number(xmas[1], 3) + ' - '
            if not title.startswith(prefix):
                return None
            title = title[len(prefix):]
        elif kind not in ('Adventskalender', 'Minifälle', 'Sammelausgabe', 'Sonderfolge', 'Special'):
            return None
    else:
        return None

    # Providers sometimes split one series into explicitly numbered, disjoint
    # catalogues. Only a position inside that exact range can use the base name.
    band = None
    span = re.fullmatch(r'(.+) ([0-9]{1,6})[-–]([0-9]{1,6})?', series)
    if span and folder == n.display_component(span[1]) and member.get('seriesAsin'):
        band = (int(span[2]), int(span[3] or 999999))
        if not position or not position.isdigit() or not band[0] <= int(position) <= band[1]:
            return None
    elif folder != expected:
        return None
    if type(book.get('id')) is int:
        title = title.removesuffix(f" (Ausgabe {book['id']})")
    if n.identity(title) not in _catalogue_titles(book, folder, position):
        return None
    return source, band


def plan(book, config, override=None, *, peers=None):
    source = n.exact_path(book.get('basePath'))
    if n.ROOT not in source.parents or len(source.parts) not in (4, 5):
        raise n.Defer('Pfad außerhalb der Hörspielvorlage')
    components(str(source.relative_to(n.ROOT)))
    if override and (override.get('mode') not in ('keep', 'assign', 'special', 'unnumbered')
                     or not override.get('source') or (override['mode'] == 'assign' and not override.get('number'))):
        raise n.Defer('Unvollständige Ausnahme')
    if (override and 'proof70' in override
            and override['proof70'] != digest({k: v for k, v in override.items() if k != 'proof70'})):
        raise n.Defer('Nachweis der Ausnahme geändert')
    if override and override.get('identity') != binding(book):
        raise n.Defer('Identität der Ausnahme geändert')
    if override and override['mode'] == 'keep':
        if override['source'] != str(source):
            raise n.Defer('Verbindlicher Sonderpfad geändert')
        return source
    if existing_layout(book, config, override, peers=peers):
        return source
    target = render(book, config, override)
    if source == target:
        return target
    if override and override['source'] != str(source):
        raise n.Defer('Quellpfad der Ausnahme geändert')
    if not override:
        # Recognise both native layouts and the exact pre-migration organizer path.
        try:
            legacy = len(source.parts) == 4 and n.already_sorted(book, source)
        except n.Defer:
            legacy = False
        if not legacy and (source.parent.name != n.display_component(book['series'])
                           or source.name != n.display_component(book['title'])):
            raise n.Defer('Abweichender benutzerdefinierter Serienpfad')
    if source in target.parents or target in source.parents or n.identity(source) == n.identity(target):
        raise n.Defer('Ziel überschneidet sich mit der Quelle')
    return target


def groups(files):
    """Keep encodings, editions and CD folders distinct. No guessed chapter merges."""
    chapters = defaultdict(list)
    for name in sorted(files):
        path = PurePosixPath(name)
        ext = path.suffix.casefold()
        if ext not in AUDIO:
            continue
        chapters[str(path.parent), ext[1:]].append(name)
    return [{'folder': folder, 'format': fmt, 'files': names}
            for (folder, fmt), names in chapters.items()]


def check_chapters(tree, facts):
    if not all(tree.get(name) is False for name in facts):
        raise n.Defer('Registrierte Datei fehlt im Quellordner')
    audio = {name for name, folder in tree.items() if not folder
             and PurePosixPath(name).suffix.casefold() in AUDIO}
    if not audio or audio - set(facts):
        raise n.Defer('Kapitel sind unvollständig oder dem Titel nicht zugeordnet')
    if any(part.startswith('.') for name in tree for part in name.split('/')):
        raise n.Defer('Technische Dateien im Quellordner prüfen')
    variants = groups(audio)
    if len({g['format'] for g in variants}) > 1:
        raise n.Defer('Gemischte Fassungen vor einem Umzug getrennt zuordnen')
    for group in variants:
        numbers = []
        for f in group['files']:
            match = re.match(r'^(?:track|kapitel|chapter)?\s*(\d{1,4})(?:\D|$)', PurePosixPath(f).stem, re.I)
            if match:
                numbers.append(int(match[1]))
        if len(numbers) > 1 and (len(set(numbers)) != len(numbers)
                or max(numbers) - min(numbers) + 1 != len(numbers)):
            raise n.Defer('Kapitelnummern doppelt oder lückenhaft')
    return variants
