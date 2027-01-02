"""One-way catalog reconciliation, independent of file layout and reading progress."""
from collections import Counter
import re
import unicodedata

from operations22 import digest

MAX_ROWS = 120000
DAY = 86400


def text(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def aliases(book):
    # A title/author match can prevent a duplicate but never authorizes a write.
    return frozenset(book['ids'])


def label(book):
    return text(book['title']), text(book['author'])


def fingerprint(row):
    return digest([row['id'], sorted(row['ids']), label(row), row['files'],
                   row['automatic'], row.get('monitored'), row.get('format'), row.get('author_id')])[:32]


def external(book):
    return any(re.fullmatch(r'asin:[A-Z0-9]{10}|isbn:(?:[0-9]{9}[0-9X]|[0-9]{13})|(?:gr|hc):[1-9][0-9]*', x)
               for x in book['ids'])


class Snapshot:
    def __init__(self, adapter):
        self.by_id = {}
        self.ids = Counter()
        self.owners = {}
        self.labels = Counter()
        self.titles = Counter()
        self.adapter = adapter
        for row in adapter.snapshot():
            if (not isinstance(row, dict) or not isinstance(row.get('id'), str)
                    or not 1 <= len(row['id']) <= 256 or row['id'] in self.by_id
                    or not all(isinstance(row.get(k), str) and len(row[k]) <= 2048 for k in ('title','author'))
                    or not isinstance(row.get('ids'), (list, tuple, set))
                    or len(row['ids']) > 50
                    or not all(isinstance(x, str) and 0 < len(x) <= 512 for x in row['ids'])
                    or type(row.get('files')) not in (bool, type(None))
                    or type(row.get('automatic')) is not bool or len(self.by_id) >= MAX_ROWS):
                raise ValueError('Katalog unvollständig oder mehrdeutig.')
            self.by_id[row['id']] = row
            self.ids.update(aliases(row))
            for key in aliases(row):
                self.owners[key] = row
            key = label(row)
            self.labels[key] += 1
            self.titles[key[0]] += 1
        self.proof = digest(sorted(map(fingerprint, self.by_id.values())))

    def __len__(self):
        return len(self.by_id)

    def coverage(self, row):
        return any(x in self.ids for x in row['ids'])

    def pair(self, row, dest):
        """None means no overlap. A contradiction must never become an addition or a deletion."""
        shared = {k for k in row['ids'] if k in dest.ids}
        if not shared:
            return None
        other = dest.owners[next(iter(shared))]
        # All identifiers shared in either direction must point to just this pair.
        if (any(dest.ids[k] != 1 or dest.owners[k] is not other for k in shared)
                or any(self.ids[k] != 1 or self.owners[k] is not row for k in other['ids'] if k in self.ids)):
            return False
        if not all(label(row)) or label(row) != label(other):
            return False
        formats = {r.get('format') for r in (row, other) if r.get('format')}
        if len(formats) > 1:
            return False
        if any(k.startswith('local:listenarr-') for k in shared) and not all(
                r.get('format') == 'audiobook' for r in (row, other)):
            return False
        for prefix in ('asin:', 'isbn:', 'gr:', 'hc:', 'local:listenarr-'):
            left = {k for k in row['ids'] if k.startswith(prefix)}
            right = {k for k in other['ids'] if k.startswith(prefix)}
            if left and right and left.isdisjoint(right):
                return False
        return True

    def unique(self, row):
        return (all(label(row)) and self.labels[label(row)] == 1 and external(row)
                and all(self.ids[x] == 1 for x in row['ids']))

    def diff(self, dest):
        missing, unclear = [], []
        for book in self.by_id.values():
            paired = self.pair(book, dest)
            if paired is not None:
                if not paired:
                    unclear.append(book)
                continue
            if (not self.unique(book) or label(book) in dest.labels or
                    (text(book['title']), '') in dest.labels):
                unclear.append(book)
            else:
                missing.append(book)
        return missing, unclear

    def eligible(self, source, growth):
        if not source or not growth.alert:
            return []
        return [r for key, r in self.by_id.items()
                if key in growth.confirmed and self.unique(r) and r['automatic']
                and r['files'] is False and r.get('monitored') is False
                and not source.coverage(r) and text(r['title']) not in source.titles]


def trust(snapshot, scope):
    return dict(scope=scope, known=sorted(snapshot.by_id), recent={}, hold={}, alert=False)


class Growth:
    """Track additions, not net changes. A flagged burst cannot age out of quarantine."""
    def __init__(self, snap, base, policy, now):
        known = set(base['known'])
        recent = base['recent']
        for key in list(recent):
            if key not in snap.by_id:
                del recent[key]
            elif not base['alert'] and now - recent[key] >= DAY:
                known.add(key)
                del recent[key]
        fresh = snap.by_id.keys() - known
        for key in fresh:
            recent.setdefault(key, now)
        self.total = len(known)
        self.count = len(fresh)
        self.loss = len(known - snap.by_id.keys())
        self.alert = bool(policy['enabled'] and self.count and (
            base['alert'] or self.count >= policy['absolute'] or
            self.total and self.count * 100 >= policy['percent'] * self.total))
        # Never propose an item seen with a file or without positive provenance.
        # Once protected it stays protected, even if a later scan loses that file.
        protected = set(base.get('protected', ())) - known
        hold = {}
        for key in fresh:
            row = snap.by_id[key]
            if not row['automatic'] or row['files'] is not False or row.get('monitored') is not False:
                protected.add(key)
            if self.alert and key not in protected:
                hold[key] = fingerprint(row)
        self.confirmed = {key for key, value in hold.items() if base['hold'].get(key) == value}
        if len(protected) > MAX_ROWS:
            raise ValueError('Referenz für den Katalogschutz neu prüfen.')
        base.update(known=sorted(known), alert=self.alert, hold=hold, protected=sorted(protected))
