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


def render(book, config, override=None):
    """The same function drives preview, intake, catalogue reservations and execution."""
    override = override or {}
    r = lookup(book, config.get('rules', []))
    text = template(r.get('template') or config.get('template', DEFAULT))
    name = r.get('folder') or r.get('name') or book.get('series')
    if not name or not book.get('title'):
        raise n.Defer('Reihe oder Titel fehlt')
    season = override.get('season', book.get('seasonNumber'))
    if season in (None, ''):
        season = book.get('season')
    if season in (None, ''):
        season = r.get('season')
    if season not in ('', None) and not re.fullmatch('[0-9]{1,4}', str(season)):
        raise n.Defer('Staffel ungeklärt')
    text = re.sub(r'\[([^\[\]]*)\]', lambda m: m[1] if season not in ('', None) else '', text)
    edition = override.get('edition') or r.get('edition') or book.get('edition')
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


def binding(book):
    # Re-use a human decision only for the same provider identity and work.
    return digest([book.get(k) for k in ('id', 'asin', 'series', 'seriesAsin', 'title', 'seriesMemberships')])


def plan(book, config, override=None):
    source = n.exact_path(book.get('basePath'))
    if n.ROOT not in source.parents or len(source.parts) not in (4, 5):
        raise n.Defer('Pfad außerhalb der Hörspielvorlage')
    components(str(source.relative_to(n.ROOT)))
    if override and override.get('identity') != binding(book):
        raise n.Defer('Identität der Ausnahme geändert')
    if override and override['mode'] == 'keep':
        if override['source'] != str(source):
            raise n.Defer('Verbindlicher Sonderpfad geändert')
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
