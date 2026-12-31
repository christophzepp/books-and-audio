"""Book catalogs without an Arr book endpoint. Never fetch media or reading progress."""
import re

from abs_client import ABSClient
from bo_client import BOClient
from catalog_match57 import MAX_ROWS, text

AUDIO = {'m4b', 'mp3', 'm4a', 'opus', 'ogg', 'flac', 'aac', 'wav'}
EBOOK = {'epub', 'kepub', 'pdf', 'cbz', 'cbr', 'cb7', 'mobi', 'azw3', 'azw', 'fb2', 'djvu'}


def _require(ok):
    if not ok:
        raise ValueError('Buchkatalog unvollständig oder mehrdeutig.')


def _text(value):
    if value is None:
        return ''
    _require(isinstance(value, str) and len(value) <= 2048)
    return value.strip()


def _authors(meta):
    authors = meta.get('authors')
    if not authors:
        return _text(meta.get('authorName') or meta.get('author'))
    if isinstance(authors, str):
        return _text(authors)
    _require(isinstance(authors, list) and len(authors) <= 100)
    names = [_text(a.get('name') if isinstance(a, dict) else a) for a in authors]
    return _text(', '.join(names)) if all(names) else ''


def _ids(meta):
    ids = set()
    provider = meta.get('providerIds') or {}
    _require(isinstance(provider, dict))
    asin = meta.get('asin') or provider.get('asin')
    if isinstance(asin, str) and re.fullmatch('[a-zA-Z0-9]{10}', asin.strip()):
        ids.add('asin:' + asin.strip().upper())
    for key in ('isbn', 'isbn10', 'isbn13'):
        raw = meta.get(key)
        if isinstance(raw, str):
            number = re.sub(r'[\s-]', '', raw).upper()
            if re.fullmatch('[0-9]{9}[0-9X]|[0-9]{13}', number):
                ids.add('isbn:' + number)
    for key, prefix in (('goodreads', 'gr:'), ('hardcover', 'hc:')):
        value = str(meta.get(key + 'Id') or provider.get(key) or '')
        if re.fullmatch('[1-9][0-9]{0,18}', value):
            ids.add(prefix + value)
    return sorted(ids)


def _files(book):
    count = book.get('fileCount')
    if count is not None:
        _require(type(count) is int and count >= 0)
    if book.get('filePath') or book.get('fileSize'):
        return True
    files = book.get('files')
    if files is not None:
        _require(isinstance(files, list) and all(isinstance(file, dict) for file in files)
                 and (count is None or count == len(files)))
        return bool(files)
    return count > 0 if count is not None else None


def _row(book, meta, files, kind, monitored=None):
    _require(isinstance(meta, dict))
    return dict(id=str(book['id']), title=_text(meta.get('title')), author=_authors(meta),
                ids=_ids(meta), files=files, automatic=False, monitored=monitored, format=kind)


def _numeric_id(book, seen):
    _require(isinstance(book, dict) and type(book.get('id')) is int
             and book['id'] > 0 and book['id'] not in seen)
    seen.add(book['id'])


def _pages(fetch, field, size, limit, remaining):
    """Zero-based pages must cover the reported, stable total exactly."""
    expected = None
    for page in range(limit):
        data = fetch(page)
        _require(isinstance(data, dict) and isinstance(data.get(field), list))
        total, items = data.get('total'), data[field]
        _require(type(total) is int and 0 <= total <= min(remaining, size * limit)
                 and expected in (None, total) and len(items) == min(size, total - page * size))
        if field == 'items' and 'bookTotal' in data:
            _require(type(data['bookTotal']) is int and data['bookTotal'] == total)
        for key, value in (('page', page), ('size' if field == 'items' else 'limit', size)):
            if field == 'items' or key in data:
                _require(type(data.get(key)) is int and data[key] == value)
        expected = total
        yield from items
        if (page + 1) * size >= total:
            return
    raise ValueError('Zu viele Katalogseiten.')


class Audiobookshelf:
    def __init__(self, request, libraries=()):
        self.request = request
        _require(isinstance(libraries, (list, tuple)) and all(isinstance(x, str) and x for x in libraries))
        self.libraries = set(libraries)

    def snapshot(self):
        data = self.request('GET', '/api/libraries')
        _require(isinstance(data, dict) and isinstance(data.get('libraries'), list)
                 and len(data['libraries']) <= 256)
        rows, libraries, seen = [], set(), set()
        for lib in data['libraries']:
            _require(isinstance(lib, dict) and lib.get('mediaType') in ('book', 'podcast'))
            if lib['mediaType'] != 'book':
                continue
            library = lib.get('id')
            _require(isinstance(library, str) and re.fullmatch('[a-zA-Z0-9_-]{1,256}', library)
                     and library not in libraries)
            libraries.add(library)
            if self.libraries and library not in self.libraries:
                continue
            path = f'/api/libraries/{library}/items'

            def fetch(page):
                return self.request('GET', path, params=dict(limit=ABSClient.PAGE_SIZE, page=page))

            for item in _pages(fetch, 'results', ABSClient.PAGE_SIZE, MAX_ROWS, MAX_ROWS - len(rows)):
                _require(isinstance(item, dict) and isinstance(item.get('id'), str)
                         and 0 < len(item['id']) <= 256 and item['id'] not in seen
                         and item.get('libraryId') == library and item.get('mediaType') == 'book'
                         and not item.get('isInvalid') and not item.get('isMissing')
                         and isinstance(item.get('media'), dict))
                seen.add(item['id'])
                media = item['media']
                for field in ('audioFiles', 'tracks'):
                    _require(media.get(field) is None or isinstance(media[field], list))
                count = media.get('numAudioFiles')
                _require(count is None or type(count) is int and count >= 0)
                _require(media.get('ebookFile') is None or isinstance(media['ebookFile'], dict))
                audio = media.get('audioFiles') or media.get('tracks') or count
                ebook = media.get('ebookFile') or _text(media.get('ebookFormat'))
                kind = 'audiobook' if audio else 'ebook' if ebook else ''
                rows.append(_row(item, media.get('metadata'), True if kind else None, kind))
        _require(self.libraries <= libraries)
        return rows


class BookOrbit:
    def __init__(self, request, libraries=()):
        self.request = request
        _require(isinstance(libraries, (list, tuple)) and all(type(x) is int and x > 0 for x in libraries))
        self.libraries = set(libraries)

    def snapshot(self):
        def fetch(page):
            return self.request('POST', '/api/v1/books/query', json=dict(
                collapseSeries=False, sort=[dict(field='title', dir='asc')],
                pagination=dict(page=page, size=BOClient.PAGE_SIZE)))

        rows, seen = [], set()
        for card in _pages(fetch, 'items', BOClient.PAGE_SIZE, BOClient.MAX_PAGES, MAX_ROWS):
            _numeric_id(card, seen)
            _require(type(card.get('libraryId')) is int and card['libraryId'] > 0)
            if self.libraries and card['libraryId'] not in self.libraries:
                continue
            _require(card.get('status') != 'missing' and not card.get('collapsedSeries'))
            files = _files(card)
            formats = card.get('formats') or []
            _require(isinstance(formats, list))
            types = {_text(value).lower() for value in formats}
            primary = []
            for file in card.get('files') or []:
                kind = _text(file.get('format')).lower()
                if file.get('role') == 'primary':
                    primary.append(kind)
                elif file.get('role') in (None, 'content'):
                    types.add(kind)
            _require(len(primary) <= 1)
            if primary:
                types = set(primary)
            audio, ebook = bool(types & AUDIO), bool(types & EBOOK)
            kind = '' if audio == ebook else 'audiobook' if audio else 'ebook'
            rows.append(_row(card, card, True if kind else files, kind))
        return rows


class Listenarr:
    def __init__(self, request):
        self.request = request

    def snapshot(self):
        items = self.request('GET', '/api/v1/library')
        _require(isinstance(items, list) and len(items) <= MAX_ROWS)
        rows, seen = [], set()
        for item in items:
            _numeric_id(item, seen)
            monitored = item.get('monitored')
            _require(monitored is None or type(monitored) is bool)
            row = _row(item, item, _files(item), 'audiobook', monitored)
            row['ids'].append('local:listenarr-' + row['id'])
            rows.append(row)
        return rows

    def add(self, row):
        # The slim library list exposes ASIN but not ISBN. Only ASIN additions
        # can therefore be verified again by the worker's complete reread.
        asins = [key[5:] for key in row['ids'] if re.fullmatch('asin:[A-Z0-9]{10}', key)]
        if (len(asins) != 1 or row.get('format') not in ('', None, 'audiobook')
                or not _text(row['title']) or not _text(row['author'])):
            return False
        path = '/api/v1/library/by-asin/' + asins[0]
        if self.request('GET', path) is not None:
            return False
        metadata = dict(asin=asins[0], title=row['title'], authors=[row['author']])
        self.request('POST', '/api/v1/library/add', json=dict(
            metadata=metadata, monitored=False, autoSearch=False))
        # Ambiguous writes must stop the batch and leave its durable intent in
        # place. A later automatic retry is unsafe until the catalog is known.
        book = self.request('GET', path)
        _numeric_id(book, set())
        _require(book.get('monitored') is False and _files(book) is not True
                 and 'asin:' + asins[0] in _ids(book)
                 and text(_text(book.get('title'))) == text(row['title'])
                 and text(_authors(book)) == text(row['author']))
        return True
