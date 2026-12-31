"""Small, native v1 API surface. No author, profile, folder or download mutations."""
import re

from catalog_match57 import fingerprint, text

API = '/api/v1/'
BOOK = API + 'book'


def positive(value):
    return type(value) is int and value > 0


def _str(value):
    return value.strip() if isinstance(value, str) else ''


def identities(book, service):
    result = set()
    for name in ('foreignBookId', 'localBookId'):
        value = str(book.get(name) or '').strip()
        if re.fullmatch(r'(?:hc|gr):[1-9][0-9]{0,18}|local:listenarr-[1-9][0-9]*', value):
            result.add(value)
        elif name == 'foreignBookId' and re.fullmatch(r'[1-9][0-9]{0,18}', value):
            result.add(('gr:' if service == 'readarr' else 'hc:') + value)
    # Migrated Chaptarr records retain the Listenarr reference in their slug.
    # The numeric localBookId is private to Chaptarr, never a Hardcover ID.
    if service == 'chaptarr' and not book.get('foreignBookId'):
        marker = re.search(r'-listenarr-([1-9][0-9]{0,18})$', _str(book.get('titleSlug')))
        if marker and _str(book.get('mediaType')).lower() == 'audiobook':
            result.add('local:listenarr-' + marker[1])
    for name, prefix in [('goodreadsBookId','gr:'), ('hardcoverBookId','hc:')]:
        value = str(book.get(name) or '')
        if re.fullmatch(r'[1-9][0-9]{0,18}', value):
            result.add(prefix + value)
    editions = book.get('editions') or []
    for item in [book] + [e for e in editions if e.get('monitored') is True]:
        for name in ('asin','audibleASIN','audibleAsin'):
            asin = _str(item.get(name)).upper()
            if re.fullmatch('[A-Z0-9]{10}', asin):
                result.add('asin:' + asin)
        for name in ('isbn','isbn13','isbn10'):
            number = re.sub(r'[\s-]', '', _str(item.get(name))).upper()
            if re.fullmatch('[0-9]{9}[0-9X]|[0-9]{13}', number):
                result.add('isbn:' + number)
    return sorted(result)


def _author(item):
    return _str(item.get('authorName') or item.get('name'))


def _files(book):
    stats = book.get('statistics') or {}
    count = stats.get('bookFileCount')
    flag = book.get('hasFiles')
    if flag is True or count or stats.get('sizeOnDisk') or book.get('bookFiles'):
        return True
    if type(count) is int and count == 0 and ('hasFiles' not in book or flag is False):
        return False
    return None


def _monitored(book):
    flags = [book.get('monitored')]
    flags.extend(book[k] for k in ('audiobookMonitored', 'ebookMonitored') if k in book)
    if any(v is True for v in flags):
        return True
    return False if all(v is False for v in flags) else None


class Arr:
    def __init__(self, service, request):
        if service not in ('chaptarr', 'readarr', 'bookshelf'):
            raise ValueError('Unbekannter Buchdienst.')
        self.service = service
        self.request = request
        self.authors = {}

    def _row(self, book):
        if (not isinstance(book, dict) or not positive(book.get('id'))
                or book.get('authorId') not in self.authors or not positive(book.get('authorId'))):
            raise ValueError('Katalog ohne eindeutige Titel- oder Autorenzuordnung.')
        options = book.get('addOptions') or {}
        automatic = (_str(options.get('addType')).casefold() == 'automatic'
                     and options.get('searchForNewBook') is False)
        return dict(id=str(book['id']), title=_str(book.get('title')),
                    author=_author(self.authors[book['authorId']]), author_id=book['authorId'],
                    ids=identities(book, self.service), files=_files(book), automatic=automatic,
                    format=_str(book.get('mediaType')).lower(), monitored=_monitored(book))

    def snapshot(self):
        self.authors.clear()
        for author in self.request('GET', API + 'author'):
            if not positive(author.get('id')) or author['id'] in self.authors:
                raise ValueError('Keine eindeutige Autorenkennung.')
            self.authors[author['id']] = author
        for book in self.request('GET', BOOK):
            yield self._row(book)

    def add(self, row):
        # A lookup from this exact service is mandatory. Never relay source IDs as
        # target-local IDs, or create an unknown author just to make a book fit.
        authors = [a for a in self.authors.values() if text(_author(a)) == text(row['author'])]
        if len(authors) != 1 or not row['author'] or not row['title']:
            return False
        author = authors[0]
        scope = row.get('format', '')
        params = dict(term=row['title'])
        if self.service == 'chaptarr' and scope in ('audiobook', 'ebook'):
            params['mediaType'] = scope
        found = self.request('GET', BOOK + '/lookup', params=params)
        if not isinstance(found, list):
            raise ValueError('Unklare Katalogsuche.')
        candidates = []
        for book in found:
            if (not isinstance(book, dict) or book.get('id') not in (0, None)
                    or text(_str(book.get('title'))) != text(row['title'])
                    or not _str(book.get('foreignBookId'))):
                continue
            provider = book.get('author') or {}
            if text(_author(provider)) != text(_author(author)):
                continue
            if provider.get('id') not in (None, 0, author['id']):
                continue
            if author.get('foreignAuthorId') and provider.get('foreignAuthorId') != author['foreignAuthorId']:
                continue
            ids = identities(book, self.service)
            if not any(k in row['ids'] and not k.startswith('local:') for k in ids):
                continue
            if any({k for k in row['ids'] if k.startswith(prefix)}
                   and {k for k in ids if k.startswith(prefix)}
                   and {k for k in row['ids'] if k.startswith(prefix)}.isdisjoint(ids)
                   for prefix in ('gr:', 'hc:', 'asin:', 'isbn:')):
                continue
            kind = _str(book.get('mediaType')).lower()
            if scope and kind and kind != scope:
                continue
            candidates.append((book, scope or kind))
        if len(candidates) != 1:
            return False
        book, kind = candidates[0]
        # Only the target's existing local author is admissible, never a lookup's
        # new author object or its broad monitoring and download defaults.
        fields = ('id','authorName','foreignAuthorId','qualityProfileId','metadataProfileId',
                  'path','rootFolderPath','monitored','tags')
        local = {k:author[k] for k in fields if k in author}
        if self.service == 'chaptarr':
            if kind not in ('audiobook','ebook'):
                return False
            local = dict(id=author['id'], authorName=_author(author))
        elif not all(local.get(k) for k in ('foreignAuthorId','qualityProfileId','metadataProfileId')):
            return False
        payload = {k:book[k] for k in ('title','foreignBookId','foreignEditionId','asin','audibleASIN',
                                       'hardcoverBookId','goodreadsBookId','goodreadsWorkId','editions') if k in book}
        payload.update(authorId=author['id'], author=local, monitored=False,
                       addOptions=dict(searchForNewBook=False,addType='manual'))
        if self.service == 'chaptarr':
            payload.update(mediaType=kind, audiobookMonitored=False, ebookMonitored=False)
        self.request('POST', BOOK, json=payload)
        return True  # A separate complete read must prove every new ID before acceptance.

    def remove(self, row):
        if (not re.fullmatch('[1-9][0-9]*', row['id']) or row.get('files') is not False
                or row.get('automatic') is not True or row.get('monitored') is not False):
            return False
        route = BOOK + '/' + row['id']
        files = self.request('GET', API + 'bookfile', params={'bookId': int(row['id'])})
        if files != []:
            return False
        latest = self.request('GET', route)
        current = self._row(latest)
        if (fingerprint(current) != fingerprint(row) or current['author_id'] != row['author_id']
                or current['format'] != row['format'] or latest.get('tags')
                or latest.get('ratings', {}).get('userRating')):
            return False
        params = dict(deleteFiles='false', addImportListExclusion='false')
        if self.service == 'chaptarr':
            params['applyToBothFormats'] = 'false'
        self.request('DELETE', route, params=params)
        return True
