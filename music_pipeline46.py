"""Resumable intake decisions. Never turns a model response into a write permission.

All jobs and previews stay in the music store. Files are pinned by the original
watcher or the regular queue. Even a learned artist hint must pass the full,
independent second Lidarr preview and the ordinary post-import receipt.
"""

import json
import re
import secrets
import sqlite3
from collections import Counter
from pathlib import Path

import ai22
from music_activation53 import intake_formats
import music22
import music_blocks32
import music_routes52
from music_advice43 import _policy, _public
from music_audio import IMPORT_AUDIO as AUDIO, Retry, Review, digest, inventory, mounted, norm, relative
from music_batch43 import policy
from music_lidarr import positive
from music_orphans40 import need, position

KEY = 'pipeline46'
PROBE_ERRORS = (ValueError, TypeError, LookupError, RuntimeError, ImportError, OSError, sqlite3.Error)
CASES = KEY + '.case.'
DEFAULT = {
    'enabled': False,
    'ai': False,
    'second': False,
    'fingerprints': True,
    'catalogue': False,
    'interval': 21600,
    'permissions': dict(repair=True, rename=True, **{'import': True}, add=False),
}
IDS = ('musicbrainz_albumid', 'musicbrainz_releasetrackid', 'musicbrainz_trackid')
TERMINAL = ('verified', 'gone', 'closed', 'stopped')
LABELS = {
    'watch': 'Ordnerwächter',
    'queue': 'Lidarr',
    'verified': 'Ziel bestätigt',
    'check': 'Zur Prüfung',
    'pending': 'Zielbeleg ausstehend',
    'retry': 'Erneut vorgemerkt',
    'hold': 'Manuelle Sperre',
    'duplicate': 'Belegte Position',
    'issue': 'Audioprüfung',
    'catalogue': 'Katalogeintrag',
    'gone': 'Eingang entfallen',
    'closed': 'Abgeschlossen',
    'stopped': 'Gesperrt',
    'manual': 'Manuelle Klärung',
}


def _scope(db):
    from music_watch45 import _environment

    return digest([_environment(db), db.get('monitor45', {})])


def _revision(db):
    return digest([_scope(db), db.get(KEY)])


def settings(db):
    profile = db.get(KEY, {})
    return profile.get('options', DEFAULT), bool(profile and profile.get('scope') != _scope(db))


def active(db):
    options, stale = settings(db)
    return options if options['enabled'] and not stale else None


def allowed(db, action):
    """Previous opt-ins remain unchanged until the first pipeline configuration."""
    options, stale = settings(db)
    return bool(
        action in DEFAULT['permissions']
        and (not db.get(KEY) and action != 'add' or (not stale and options['permissions'][action]))
    )


def _save(db, data):
    options = data.get('options')
    need(
        isinstance(options, dict)
        and set(options) == set(DEFAULT)
        and isinstance(options['permissions'], dict)
        and options['permissions'].keys() == DEFAULT['permissions'].keys()
        and all(type(options[k]) is bool for k in DEFAULT if k not in ('interval', 'permissions'))
        and all(type(v) is bool for v in options['permissions'].values())
        and type(options['interval']) is int
        and 300 <= options['interval'] <= 604800,
        'Alle Optionen, Rechte und ein gültiges Prüfintervall angeben',
    )
    need(not options['second'] or options['ai'], 'Für die Zweitmeinung die Analyse aktivieren')
    need(
        not options['permissions']['add'] or options['catalogue'] and options['permissions']['import'],
        'Neue Alben erfordern Katalogprüfung und Importrecht',
    )
    need(not db.pending(), 'Zuerst offene Zielbelege abwarten')
    db.put(KEY, {'scope': _scope(db), 'options': options, 'generation': secrets.token_hex(8)})


def _rows(db):
    # Iterate in bounded pages on SQLite as well as a server-backed music module.
    start = CASES
    while True:
        page = db.db.execute(
            "SELECT k,v,j.status FROM meta LEFT JOIN jobs j ON j.id=substr(k,length('pipeline46.case.')+1) WHERE k>? AND k GLOB 'pipeline46.case.*' ORDER BY k LIMIT 100",
            (start,),
        ).fetchall()
        for start, value, status in page:
            row = json.loads(value)
            if status in ('gone', 'closed', 'stopped', 'finished', 'verified'):
                row.update(state='closed' if status == 'finished' else status, next=0)
            elif status in music22.PENDING:
                row.update(state='pending', next=0)
            yield row
        if len(page) < 100:
            return


def _result(db, details=False, offset=0):
    options, stale = settings(db)
    out = {
        'enabled': options['enabled'],
        'stale': stale,
        'ai': options['ai'],
        'second': options['second'],
        'records': 0,
        'waiting': 0,
        'verified': 0,
        'duplicates': 0,
        'albums': 0,
        'cached': 0,
        'recurring': 0,
        'next': 0,
    }
    sources, releases, issues = Counter(), Counter(), Counter()
    recent = []
    for row in _rows(db):
        out['records'] += 1
        out['verified'] += row['state'] == 'verified'
        out['duplicates'] += bool(row.get('duplicates'))
        out['albums'] += bool(row.get('added'))
        out['cached'] += bool(row.get('ai', {}).get('cached'))
        if row.get('failures'):
            sources[row['source']] += 1
            issues[row['issue']] += 1
            if row.get('release'):
                releases[row['release']] += 1
            out['recurring'] += row['failures'] > 1
        if row['state'] not in TERMINAL:
            out['waiting'] += 1
            if row.get('next') and (not out['next'] or row['next'] < out['next']):
                out['next'] = row['next']
        if details:
            recent.append((row['at'], row['id'], row['state'], row['next']))
    if not details:
        return out

    def top(counter):
        return [{'name': name, 'count': count} for name, count in counter.most_common(10) if count >= 2]

    rules = db.get(KEY + '.rules', {})
    page = []
    for _, ident, state, due in sorted(recent, reverse=True)[offset : offset + 25]:
        row = db.get(CASES + ident)
        page.append(
            dict(
                row,
                state=state,
                next=due,
                label=LABELS.get(state, state),
                proof=digest(row),
                rule=rules.get(row.get('binding')),
                retryable=state not in (*TERMINAL, 'pending', 'manual'),
            )
        )
    return {
        'summary': out,
        'options': options,
        'revision': _revision(db),
        'records': page,
        'offset': offset,
        'patterns': {'sources': top(sources), 'releases': top(releases), 'issues': top(issues)},
        'rules': [dict(id=k, **r) for k, r in rules.items()],
        'global_fingerprints': policy(db)['fingerprints'],
        'global_repairs': policy(db)['repairs'],
    }


def summary(db):
    return _result(db)


def _routes(ctx):
    try:
        selected, why = _policy(ctx)
        if selected:
            return {'routes': selected[2], 'mode': selected[1]['mode'], 'error': ''}
        return {
            'routes': [],
            'mode': '',
            'error': ai22.ERRORS.get(why, 'KI-Profil oder Datenfreigabe fehlt'),
        }
    except PROBE_ERRORS:
        return {'routes': [], 'mode': '', 'error': 'KI-Konfiguration nicht abrufbar'}


def handle(db, ctx, action, payload):
    offset = payload.get('offset', 0)
    need(type(offset) is int and 0 <= offset <= 10000000, 'Ungültige Seite')
    if action != 'pipeline46_status':
        need(
            payload.get('confirmed') is True and payload.get('revision') == _revision(db),
            'Ansicht neu laden und Änderung bestätigen',
        )
        if action == 'pipeline46_save':
            _save(db, payload)
        elif action == 'pipeline46_forget':
            rules = db.get(KEY + '.rules', {})
            key = payload.get('id')
            need(
                isinstance(key, str) and digest(rules.get(key)) == payload.get('proof') and key in rules,
                'Regel wurde bereits geändert',
            )
            del rules[key]
            db.put(KEY + '.rules', rules)
        else:
            need(
                active(db) and action in ('pipeline46_rule', 'pipeline46_retry'),
                'Automatische Neubewertung aktivieren und Profil bestätigen',
            )
            ident = payload.get('id')
            need(isinstance(ident, str) and re.fullmatch('[a-f0-9]{64}', ident), 'Prüfkennung fehlt')
            case = db.get(CASES + ident)
            need(
                case
                and case.get('scope') == _scope(db)
                and digest(case) == payload.get('proof')
                and case['state'] not in (*TERMINAL, 'pending', 'manual'),
                'Fall nicht mehr aktuell oder bereits übergeben',
            )
            if action == 'pipeline46_rule':
                rules = db.get(KEY + '.rules', {})
                binding = case.get('binding')
                choice = payload.get('choice')
                need(
                    binding and (binding in rules or len(rules) < 500) and case.get('release'),
                    'Ausgabe nicht eindeutig oder Regelgrenze erreicht',
                )
                candidate = next((x for x in case.get('candidates', []) if x['id'] == choice), None)
                need(
                    choice == 'hold' or candidate and candidate['exact'] and case['kind'] == 'watch',
                    'Nur eine passende, vorliegende Ausgabe kann vorgemerkt werden',
                )
                rules[binding] = {
                    'choice': choice,
                    'source': case['source'],
                    'release': case['release'],
                    'title': candidate['title'] if candidate else 'Manuell prüfen',
                }
                db.put(KEY + '.rules', rules)
            case.update(next=1, force=True)
            db.put(CASES + ident, case)
    result = _result(db, True, offset)
    for rule in result['rules']:
        rule['proof'] = digest({k: v for k, v in rule.items() if k != 'id'})
    result['model'] = _routes(ctx)
    return result


def _text(value):
    try:
        return _public(value)
    except Review:
        return ''


def _new(db, key, kind, source, now):
    row = db.get(CASES + key, {})
    scope = _scope(db)
    if row.get('scope') != scope:
        row = {
            'scope': scope,
            'id': key,
            'kind': kind,
            'source': _text(source) or LABELS[kind],
            'failures': 0,
        }
    row.update(at=now, state='check', next=0)
    row.pop('force', None)
    row.pop('probe', None)
    row.pop('recognition', None)
    return row


def _store(db, row, state, now, issue='', *, soon=False):
    row.update(at=now, state=state, next=0)
    if issue:
        row['issue'] = issue
        row['failures'] = row.get('failures', 0) + 1
    if state not in (*TERMINAL, 'pending', 'manual', 'hold'):
        delay = active(db)['interval']
        row['next'] = now + (
            min(delay, 300) if soon else min(604800, delay * 2 ** min(6, max(0, row['failures'] - 1)))
        )
    db.put(CASES + row['id'], row)


def _issue(exc):
    text = norm(str(exc))
    for label, keys in (
        ('Position bereits belegt', ('bereits belegt', 'bereits vorhanden', 'bereits zugeordnet')),
        ('Ausgabe oder Position unklar', ('ausgabe', 'position', 'kennung', 'vorschau', 'edition')),
        ('Qualitätsprofil', ('qualität', 'quality')),
        ('Tags oder Laufzeit', ('metadaten', 'tags', 'laufzeit')),
        ('Audioprüfung', ('audio', 'flac', 'mp3', 'wav', 'tonspur', 'riff')),
        ('Freigabe oder Schutzregel', ('berechtigung', 'freigabe', 'gesperrt', 'geschützt')),
        ('Eingang oder Dienst nicht bereit', ('arbeit', 'wart', 'eingang', 'zugriff', 'geändert')),
    ):
        if any(k in text for k in keys):
            return label
    return 'Zuordnung nicht bestätigt'


def _guid(text):
    return bool(
        isinstance(text, str)
        and re.fullmatch('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', text)
        and text != '00000000-0000-0000-0000-000000000000'
    )


def _metadata(evidence):
    tracks = []
    for proof in evidence:
        stream = proof['stream40']
        old = proof['old']
        tracks.append(
            {
                'artist': _text(old.get('albumartist') or old.get('artist')),
                'album': _text(old.get('album')),
                'title': _text(old.get('title')),
                'disc': position(old.get('discnumber') or '1'),
                'number': position(old.get('tracknumber')),
                'duration': round(1000 * stream[4] / stream[1]),
                'ids': [old.get(key, '') for key in IDS],
            }
        )
    return tracks


def _common(tracks, field):
    values = {norm(t.get(field)) for t in tracks}
    return tracks[0][field] if len(values) == 1 and '' not in values else ''


def _describe(row, tracks):
    artist = _common(tracks, 'artist')
    title = _common(tracks, 'album')
    releases = {x['ids'][0] for x in tracks}
    release = next(iter(releases)) if len(releases) == 1 else ''
    if not _guid(release):
        release = ''
    row.update(artist=artist, title=title, release=release, tracks=len(tracks), binding='')
    if artist and title and release:
        row['binding'] = digest(
            [row['scope'], row['kind'], row['source'], norm(artist), norm(title), release]
        )


def _rule(db, row):
    return db.get(KEY + '.rules', {}).get(row.get('binding'), {}).get('choice')


def _progress(ctx):
    music22.require_window(ctx)


def _index(db, ctx, row, files, evidence, tracks):
    """Only new or changed files are decoded by Chromaprint. PCM equality is
    reported separately, never used to remove, skip or replace a recording."""
    from contextlib import ExitStack

    from music_fingerprint43 import MIN_SECONDS, Fingerprints

    options = active(db)
    fp_enabled = options['fingerprints'] and policy(db)['fingerprints']
    stats = Counter()
    known = set()
    with ExitStack() as stack:
        index = None
        if fp_enabled and evidence:
            try:
                index = stack.enter_context(
                    Fingerprints(Path(ctx['root']).resolve() / 'intake46.sqlite')
                )
            except PROBE_ERRORS:
                stats['unavailable'] += 1
        for proof, t in zip(evidence, tracks, strict=True):
            _progress(ctx)
            rel = proof['source40']
            signature = files[rel]
            t['input52'] = dict(rel=rel, stamp=signature, artist=_text(proof['old'].get('artist')),
                                sha256=proof.get('original'), pcm=proof.get('pcm'))
            ident = digest([row['id'], rel])
            key = digest(proof['stream40'])
            if key in known:
                stats['repeated'] += 1
            known.add(key)
            if index and t['duration'] >= MIN_SECONDS * 1000:
                try:
                    result = index.observe(music22.DOWNLOADS, rel, signature, t['duration'])
                    stats[result['status']] += 1
                    stats['sample'] += len(result['matches'])
                    proof['sample46'] = result['key']
                except PROBE_ERRORS:
                    stats['skipped'] += 1
            # A damaged or unavailable advisory index must not produce evidence.
            try:
                import media48

                hits = media48.find(ctx, 'music', fingerprint=proof['pcm'], limit=20)
                for hit in hits:
                    if (
                        hit.get('item') != ident
                        and (hit.get('checks') or {}).get('stream40') == proof['stream40']
                    ):
                        stats['library' if hit['source'] != 'Lidarr-Inbox' else 'inbox'] += 1
                media48.record(
                    ctx,
                    'music',
                    'Lidarr-Inbox',
                    ident,
                    path=rel,
                    stamp=signature,
                    checksum=proof['original'],
                    fingerprint=proof['pcm'],
                    metadata={k: v for k, v in t.items() if k not in ('ids', 'input52')},
                    checks={'stream40': proof['stream40'], 'sample': proof.get('sample46', '')},
                    repair=proof['changes'],
                )
            except PROBE_ERRORS:
                stats['index_error'] += 1
    row.update(
        fingerprint=dict(stats),
        duplicates=stats['repeated'] + stats['inbox'] + stats['library'],
        repairs=sum(bool(p.get('changes')) for p in evidence),
    )


def _artists(api, cfg, artist):
    from library47_services import artist_rows
    if not artist:
        return []
    matches = []
    for a in artist_rows(api):
        if (
            norm(a.get('artistName')) == norm(artist)
            and a.get('monitored') is True
            and not set(a.get('tags') or []).intersection(cfg['protected_tags'])
        ):
            relative(a['path'], cfg['library'])
            positive(a['id'])
            matches.append(a)
    return matches


def _candidate(artist, album, edition, row):
    title = _text(album.get('title'))
    release = edition.get('foreignReleaseId')
    group = album.get('foreignAlbumId')
    if not title or not _guid(release) or not _guid(group):
        return None
    local = (positive(artist['id']), positive(album['id']), positive(edition['id']))
    exact = bool(
        row.get('binding')
        and norm(title) == norm(row['title'])
        and norm(artist.get('artistName')) == norm(row['artist'])
        and release == row['release']
    )
    return {
        'id': digest([local, group, release]),
        'title': title,
        'artist': _text(artist.get('artistName')),
        'edition': _text(edition.get('title')) or title,
        'year': _text(str(album.get('releaseDate') or '')[:4]),
        'tracks': positive(edition['trackCount']),
        'exact': exact,
        'artistId': local[0],
        'albumId': local[1],
        'release': local[2],
        'mbrelease': release,
        'group': group,
    }


def _local(db, api, row, artists):
    """Only active, monitored and protected-tag-free entries yield hints."""
    from music_match43 import _album

    rows = []
    for artist in artists[:4]:
        for album in api.get('album', artistId=artist['id']):
            if (
                album.get('artistId') != artist['id']
                or album.get('monitored') is not True
                or album.get('secondaryTypes')
                or norm(album.get('albumType')) not in ('album', 'single', 'ep')
            ):
                continue
            active_releases = [r for r in album.get('releases', []) if r.get('monitored') is True]
            if len(active_releases) != 1:
                continue
            edition = active_releases[0]
            key = _album(album.get('title'), False)
            if norm(edition.get('status')) != 'official' or not (
                edition.get('foreignReleaseId')
                and edition.get('foreignReleaseId') == row['release']
                or key
                and key in (_album(row['title'], False), _album(row['title'], True, album['albumType']))
            ):
                continue
            candidate = _candidate(artist, album, edition, row)
            if candidate:
                rows.append(candidate)
    return sorted(rows, key=lambda x: (not x['exact'], x['id']))[:20]


def _whole(tracks):
    if not tracks or not all(
        t['title'] and t['number'] and t['disc'] and all(_guid(i) for i in t['ids']) for t in tracks
    ):
        return False
    if any(len({t['ids'][i] for t in tracks}) != len(tracks) for i in (1, 2)):
        return False
    positions = sorted((int(t['disc']), int(t['number'])) for t in tracks)
    discs = Counter(d for d, _ in positions)
    return sorted(discs) == list(range(1, len(discs) + 1)) and positions == [
        (d, n) for d in sorted(discs) for n in range(1, discs[d] + 1)
    ]


def _catalog_target(db, api, row, tracks, artist):
    """Require one official release of the complete tagged download. Never
    create an artist or override an existing entry, exclusion or profile."""
    from imports23 import filter_reason
    from music_discovery import lidarr_preview

    aid = artist.get('foreignArtistId')
    if not (row.get('binding') and _guid(aid) and _whole(tracks)):
        return
    term = row['artist'] + ' ' + row['title']
    if len(term) > 240:
        return
    candidates = []
    for album in api.get('album/lookup', term=term):
        known = album.get('artist') or {}
        if (
            known.get('foreignArtistId') != aid
            or norm(known.get('artistName')) != norm(row['artist'])
            or norm(album.get('title')) != norm(row['title'])
            or album.get('secondaryTypes')
            or norm(album.get('albumType')) not in ('album', 'single', 'ep')
            or not _guid(album.get('foreignAlbumId'))
        ):
            continue
        editions = [r for r in album.get('releases', []) if r.get('foreignReleaseId') == row['release']]
        if (
            len(editions) == 1
            and norm(editions[0].get('status')) == 'official'
            and editions[0].get('trackCount') == len(tracks)
        ):
            candidates.append(album)
    if len(candidates) != 1 or candidates[0].get('id'):
        return
    terms = [row['title'], row['artist'], *[t['title'] for t in tracks]]
    if filter_reason(db.config, artist, candidates[0], terms, len(tracks)) or any(
        norm(x) in norm(' '.join(terms)) for x in db.config['exclude']
    ):
        return
    group = candidates[0]['foreignAlbumId']
    for existing in api.get('album', artistId=artist['id']):
        if (
            existing.get('foreignAlbumId') == group
            or norm(existing.get('title')) == norm(row['title'])
            or any(r.get('foreignReleaseId') == row['release'] for r in existing.get('releases', []))
        ):
            return
    preview = lidarr_preview(api, db.config, {'kind': 'album', 'term': term, 'id': group})
    body = preview['body']
    need(
        not preview['newArtist']
        and body.get('artistId') == artist['id']
        and body['artist'].get('foreignArtistId') == aid
        and norm(body['title']) == norm(row['title'])
        and body.get('foreignAlbumId') == group
        and body['addOptions'] == {'searchForNewAlbum': False},
        'Katalogvorschau hat sich geändert',
    )
    # Only the separate add grant allows monitoring this one NEW album.
    return dict(body, monitored=True)


def _add(db, api, ctx, row, tracks, artist, checkpoint):
    import safety50

    key = KEY + '.album.' + digest([db.config['url'], row['release']])
    saved = db.get(key)
    if saved:
        row['catalogue'] = saved['state']
        row['added'] = saved['state'] == 'angelegt'
        return False
    body = _catalog_target(db, api, row, tracks, artist)
    if not body:
        return False
    row['catalogue'] = 'passendes Album fehlt'
    if not (allowed(db, 'add') and allowed(db, 'import')):
        return False
    checkpoint()
    checked = _artists(api, db.config, row['artist'])
    need(
        len(checked) == 1
        and checked[0]['id'] == artist['id']
        and _catalog_target(db, api, row, tracks, checked[0]) == body,
        'Katalogdaten erneut prüfen',
    )
    checkpoint()
    safety50.library(db, ctx)
    _progress(ctx)
    record = {
        'group': body['foreignAlbumId'],
        'artist': body['artistId'],
        'state': 'Antwort unklar · keine Wiederholung',
    }
    db.put(key, record)
    row['catalogue'] = record['state']
    result = api.call('album', data=body)
    ident = positive(result['id'])
    fresh = api.get('album/' + str(ident))
    need(
        fresh.get('id') == ident
        and fresh.get('foreignAlbumId') == record['group']
        and fresh.get('artistId') == record['artist']
        and fresh.get('monitored') is True
        and norm(fresh.get('title')) == norm(body['title']),
        'Katalogeintrag nicht bestätigt',
    )
    db.put(key, dict(record, state='angelegt', id=ident))
    row.update(catalogue='angelegt', added=True)
    return True


def _answer(ctx, row, tracks, options):
    """Use only the vetted destinations and field set, even across a profile
    edit between the preview and the request. The AI store handles cache,
    independent second opinion, encrypted receipts, reservations and quotas."""
    row['ai'] = {}
    if not options['ai']:
        return
    selected, error = _policy(ctx)
    if not selected:
        row['ai'] = {'error': ai22.ERRORS.get(error, 'KI-Profil oder Datenfreigabe fehlt')}
        return
    task, profile, routes = selected
    second = profile.get('second')
    if second and any(
        norm(x['model']) == norm(second['model']) for x in [profile['effective'], *profile['fallback']]
    ):
        row['ai'] = {'error': 'Für die zweite Meinung ein anderes Modell wählen'}
        return
    count = profile['batch']
    candidates = row.get('candidates', [])[:count]
    payload = {
        'title': row['title'] or 'Ungeklärter Musikimport',
        'artist': row['artist'],
        'service': 'Lidarr',
        'context': row.get('issue', 'Zuordnung prüfen'),
        'count': len(tracks),
        'matches': row.get('fingerprint', {}).get('sample', 0),
        'tracks': [{k: t[k] for k in ('title', 'disc', 'number', 'duration')} for t in tracks[:count]],
        'candidates': [
            {k: c[k] for k in ('id', 'title', 'artist', 'year', 'edition')} | {'count': c['tracks']}
            for c in candidates
        ],
    }
    prepared = ai22._prepare(task, profile, payload, ctx)
    preview = ai22._preview_id(task, profile, prepared, routes)
    _progress(ctx)
    answer = ai22.invoke('music.match', payload, ctx, service='lidarr', preview_id=preview)
    if not answer.get('ok'):
        row['ai'] = {'error': ai22.ERRORS.get(answer.get('code'), 'Keine bestätigte KI-Antwort')}
        return
    extra = answer.get('second', {})
    valid_second = bool(
        second
        and extra.get('ok')
        and norm(extra['model']) != norm(answer['model'])
        and not answer.get('warning')
        and extra.get('candidate_id') == answer.get('candidate_id')
    )
    required = bool(options['second'] or second)
    warning = answer.get('warning', '')
    if required and not valid_second and not warning:
        warning = 'Unabhängige zweite Meinung fehlt'
    models = [x for x in (answer, extra) if x.get('ok')]
    row['ai'] = {
        'model': answer['model'],
        'provider': answer['provider'],
        'reason': answer.get('reason', '')[:600],
        'second': extra.get('model', ''),
        'second_reason': extra.get('reason', '')[:300],
        'mode': answer.get('mode'),
        'confidence': answer.get('confidence', 0),
        'warning': warning,
        'candidate': answer.get('candidate_id'),
        'cached': all(x.get('cached') for x in models),
        'tokens': sum(x.get('tokens', 0) for x in models if not x.get('cached')),
        'basis': [x.get('basis', 'unknown') for x in models],
        'cost': sum(x.get('cost', 0) for x in models if not x.get('cached')),
    }
    if (
        answer.get('mode') == 'auto'
        and not warning
        and answer.get('confidence', 0) >= 0.95
        and len(candidates) == len(row.get('candidates', []))
        and len(tracks) <= count
    ):
        matches = [c for c in candidates if c['id'] == answer.get('candidate_id') and c['exact']]
        if len(matches) == 1:
            return matches[0]


def _record_media(ctx, row, evidence, *, verified=False):
    for proof in evidence:
        if not proof.get('source40'):
            continue
        try:
            import media48

            ident = digest([row['id'], proof['source40']])
            data = {'ai': dict(row.get('ai', {}), **({'recognition': row['recognition']} if row.get('recognition') else {}))}
            if verified:
                previous = media48.get(ctx, 'music', 'Lidarr-Inbox', ident)
                if (
                    not previous
                    or previous['checksum'] != proof.get('original')
                    or previous['fingerprint'] != proof.get('pcm')
                ):
                    row['index_error'] = True
                    continue
                data.update(
                    confirmed={'job': row['id'], 'at': row['at']},
                    mapping={'track': proof.get('track'), 'release': row.get('release')},
                )
            media48.record(ctx, 'music', 'Lidarr-Inbox', ident, **data)
        except PROBE_ERRORS:
            if verified:
                raise
            row['index_error'] = True
            break


def _advise(ctx, row, tracks, options, evidence):
    try:
        # Discovery already ran the configured model. Do not follow with
        # an empty candidate request when the catalogue still has no match.
        if row.get('recognition') and not row.get('candidates'):
            row['ai'] = {} if row['recognition']['processed'] else {'error': 'KI-Erkennung nicht bestätigt'}
            answer = None
        else:
            answer = _answer(ctx, row, tracks, options)
    except PROBE_ERRORS:
        row['ai'] = {'error': 'Analyse oder Freigabe prüfen'}
        answer = None
    _record_media(ctx, row, evidence)
    return answer


def receipt(db, ctx, job, now):
    row = db.get(CASES + job['id'])
    if row and job['status'] == 'verified' and job.get('receipt'):
        row.update(at=now)
        evidence = job.get('evidence', [])
        if row.get('kind') == 'queue':
            actions = {x['track']: x['file'] for x in job['plan']['actions']}
            folder = relative(job['row']['outputPath'], db.config['inbox'])
            evidence = [
                dict(p, source40=str(folder / actions[p['track']]))
                for p in evidence
                if p['track'] in actions
            ]
        _record_media(ctx, row, evidence, verified=True)
        _store(db, row, 'verified', now)


def expire_watch(db, previous, current, now):
    if not db.get(KEY):
        return
    for key, item in previous.items():
        ident = item.get('job')
        if not ident or current.get(key, {}).get('job') == ident:
            continue
        row = db.get(CASES + ident)
        if row and row['state'] not in (*TERMINAL, 'pending'):
            _store(db, row, 'gone', now)


def due_watch(db, now):
    """Build the deferral list once per tick, never once per held packet.
    A missing assessment includes older, stable packets from Beta 45."""
    if not active(db):
        return lambda _ident: False
    held = set()
    scope = _scope(db)
    rules = db.get(KEY + '.rules', {})
    query = """SELECT k,json_extract(v,'$.state'),json_extract(v,'$.next'),json_extract(v,'$.binding')
           FROM meta WHERE k GLOB 'pipeline46.case.*' AND json_extract(v,'$.kind')='watch'
           AND json_extract(v,'$.scope')=?"""
    for key, state, due, binding in db.db.execute(query, (scope,)):
        if (
            rules.get(binding, {}).get('choice') == 'hold'
            if state == 'hold'
            else not due or int(due) > now
        ):
            held.add(key[len(CASES) :])
    return lambda ident: ident not in held


class Watch:
    def __init__(self, db, api, ctx, p, job, files, now, checkpoint):
        self.db, self.api, self.ctx = db, api, ctx
        self.job, self.files, self.now, self.checkpoint = job, files, now, checkpoint
        self.options = active(db)
        self.row = _new(db, job['id'], 'watch', p['name'], now) if self.options else None
        self.tracks = []
        self.analyzed = False
        self.added = False
        self.paused = False

    def choose(self, directory, repairs):
        from music_watch45 import _choose

        db, api, job, row = self.db, self.api, self.job, self.row
        if not self.options:
            return _choose(api, db.config, job, directory, repairs)
        self.tracks = _metadata(job['evidence'])
        _describe(row, self.tracks)
        _index(db, self.ctx, row, self.files, job['evidence'], self.tracks)
        self.paused = _rule(db, row) == 'hold'
        need(not self.paused, 'Ausgabe nach manueller Regel zurückgestellt')
        try:
            chosen = _choose(api, db.config, job, directory, repairs)
        except Review as exc:
            if isinstance(exc, Retry):
                raise
            row['issue'] = _issue(exc)
            row['candidates'] = []
            try:
                self.checkpoint()
                artists = _artists(api, db.config, row['artist'])
                row['candidates'] = _local(db, api, row, artists)
                if (
                    self.options['catalogue']
                    and len(artists) == 1
                    and not row['candidates']
                    and row['binding']
                    and _whole(self.tracks)
                    and not any(
                        t.get('track') or t.get('changes', {}).get('edition45') for t in job['evidence']
                    )
                ):
                    self.added = _add(db, api, self.ctx, row, self.tracks, artists[0], self.checkpoint)
            except PROBE_ERRORS:
                row['catalogue'] = row.get('catalogue') or 'Katalogprüfung nicht bestätigt'
            if self.added:
                raise Review('Album angelegt, Titelliste bei Wiedervorlage erneut prüfen') from None
            self.analyzed = True
            music_routes52.pipeline(db, api, self.ctx, row, self.tracks, self.options, self.checkpoint)
            advice = _advise(self.ctx, row, self.tracks, self.options, job['evidence'])
            choice = _rule(db, row)
            if choice:
                advice = next((x for x in row['candidates'] if x['id'] == choice and x['exact']), None)
            if (
                not advice
                or not row['binding']
                or any(p.get('track') or p.get('changes', {}).get('edition45') for p in job['evidence'])
            ):
                raise
            # A hint only narrows the next read-only manual-import preview.
            # No ID from a model can be written into an import plan.
            self.checkpoint()
            chosen = _choose(api, db.config, job, directory, repairs, hint=advice)
            row['hint'] = 'Regel' if choice else 'KI'
        choices, current = chosen
        row.update(
            target=choices[0]['target']['albumId'],
            repairs=sum(bool(p.get('changes')) for p in job['evidence']),
        )
        return choices, current

    def failure(self, exc):
        if not self.options or isinstance(exc, Retry):
            return
        row = self.row
        issue = _issue(exc)
        if self.added:
            issue = 'Titelliste aus Lidarr abwarten'
        if self.paused:
            issue = 'Ausgabe nach manueller Regel zurückgestellt'
        if not self.tracks:
            self.tracks = _metadata(self.job['evidence'])
            _describe(row, self.tracks)
        if not self.analyzed and not self.added and not self.paused and self.ctx['media_allowed']():
            row['issue'] = issue
            # A failed copy can leave valid files before the failure.
            row['candidates'] = []
            try:
                music_routes52.pipeline(self.db, self.api, self.ctx, row, self.tracks, self.options, self.checkpoint)
            except PROBE_ERRORS:
                row['ai'] = {'error': 'Erneute Prüfung der Quelle erforderlich'}
            else:
                _advise(self.ctx, row, self.tracks, self.options, self.job['evidence'])
        state = (
            'catalogue'
            if self.added
            else 'hold'
            if self.paused
            else 'duplicate'
            if issue == 'Position bereits belegt'
            else 'check'
        )
        if state == 'duplicate':
            row['duplicates'] = max(1, row.get('duplicates', 0))
        _store(self.db, row, state, self.now, issue, soon=self.added)

    def pending(self):
        if self.options:
            _store(self.db, self.row, 'pending', self.now)


def _probe_job(db, api, ctx, job, row):
    """Inspect an isolated copy. Never touch originals or any prior working
    directory. Repeat the normal queue and client checks before and after."""
    from music_recovery import album_open, begin_work, cleanup_failed
    from music_watch45 import _copy, _safe

    cfg = db.config
    data = job['row']
    _progress(ctx)
    music_blocks32.check(db, data, api=api)
    folder = music22.folder_of(data, cfg)
    _safe(db, data['outputPath'])
    album_open(db, data['albumId'])
    music22.refresh(api, cfg, data, first_trial=True)
    entries = inventory(music22.DOWNLOADS, folder, cfg)
    need(entries and all(sig[-1] == 1 for sig in entries.values()), 'Keine unabhängigen Dateien')
    files = {}
    for name, sig in entries.items():
        rel = folder / name
        if rel.suffix.lower() not in AUDIO:
            continue
        need(
            '.books-audio-trash50' not in rel.parts and rel.suffix.lower()[1:] in intake_formats(cfg),
            'Gesperrtes Format oder Pfad',
        )
        files[str(rel)] = sig
    need(files, 'Kein Audio vorhanden')
    revision = '53' if any(Path(rel).suffix.lower() == '.wav' for rel in files) else '52'
    snapshot = digest([entries, db.get(KEY)['generation'], revision])
    cached = db.get(KEY + '.audio.' + job['id'], {})
    if cached.get('stamp') == snapshot and cached.get('scope') == row['scope']:
        return cached['tracks']
    token = secrets.token_hex(16)
    draft = {'id': job['id'], 'work': token, 'evidence': []}
    directory = mounted(music22.STAGE) / token
    directory.mkdir(mode=0o750)
    begin_work(draft, directory)
    try:
        repairs = policy(db)['repairs'] and allowed(db, 'repair')
        for rel, sig in sorted(files.items()):
            _progress(ctx)
            _copy(draft, directory, rel, sig, repairs)
        tracks = _metadata(draft['evidence'])
        _index(db, ctx, row, files, draft['evidence'], tracks)
        music22.refresh(api, cfg, data, first_trial=True)
        need(inventory(music22.DOWNLOADS, folder, cfg) == entries, 'Quelle wurde verändert')
        db.put(KEY + '.audio.' + job['id'], {'stamp': snapshot, 'scope': row['scope'], 'tracks': tracks})
        return tracks
    finally:
        cleanup_failed(draft)
        if draft.get('prep_error'):
            row['cleanup'] = token


def _eligible(db, job):
    row = job.get('row') or {}
    return (
        job.get('config') == digest(db.config)
        and row.get('downloadClient') == db.config['client']
        and row.get('status') == 'completed'
        and row.get('trackedDownloadState') == 'importFailed'
        and row.get('downloadId')
        and job['id'] == music22.identity(db.config, row)
        and job['status'] in ('review', 'quarantine', 'waiting')
        and not any(
            job.get(k)
            for k in (
                'sent_at',
                'command',
                'body',
                'undo_for',
                'arr25_mapping',
                'manifest40',
                'monitor45',
                'block_requested',
                'prep_error',
            )
        )
    )


def _review_queue(db, api, ctx, job, row, options, now):
    data = job['row']
    plan = job.get('plan') or {}
    row.update(issue=_issue(job['reason']), candidates=[])
    may_retry = (
        job['status'] == 'review'
        and music22.ready(db.config, data)
        and not any(job.get(k) for k in ('defect', 'work', 'prep'))
    )
    tracks = []
    if may_retry:
        try:
            tracks = _probe_job(db, api, ctx, job, row)
        except PROBE_ERRORS as exc:
            row['probe'] = _issue(exc)
            may_retry = False
    _describe(row, tracks)
    row['title'] = row['title'] or _text(plan.get('album'))
    row['artist'] = row['artist'] or _text(plan.get('artist'))
    if not row['release'] and _guid(plan.get('mbid')):
        row['release'] = plan['mbid']
    if _rule(db, row) == 'hold':
        _store(db, row, 'hold', now, row['issue'])
        return
    try:
        artist = api.get('artist/' + str(positive(data['artistId'])))
        info = api.album(data)
        album, edition = info[:2]
        row['title'] = row['title'] or _text(album.get('title'))
        row['artist'] = row['artist'] or _text(artist.get('artistName'))
        candidate = _candidate(artist, album, edition, row)
        if candidate:
            row['candidates'] = [candidate]
    except PROBE_ERRORS:
        row['catalogue'] = 'Ausgabe nicht bestätigt'
    from imports24 import guard
    if may_retry or (
        not (data.get('artistId') and data.get('albumId'))
        and not plan.get('policy_block') and plan.get('triage') != 'env'
        and not guard(db.config, data.get('outputPath'))
    ):
        # Release label only on detached completed jobs. Do not open their paths.
        if not tracks and job['status'] != 'quarantine':
            row['queueName52'] = str(data.get('title') or '')
        try:
            music_routes52.pipeline(db, api, ctx, row, tracks, options, lambda: _progress(ctx))
        finally:
            row.pop('queueName52', None)
    _advise(
        ctx,
        row,
        tracks,
        options,
        [
            {'source40': str(music22.folder_of(data, db.config) / name)}
            for name in job.get('input_files', [])
            if tracks
        ],
    )
    if not may_retry or row.get('cleanup'):
        state = (
            'manual'
            if row.get('cleanup') or job['status'] == 'quarantine' or job.get('work')
            else 'check'
        )
        _store(db, row, state, now, row['issue'])
        return
    # Re-open only the preflight step. Applying requires the current automatic
    # or explicit user approval, a fresh queue and the ordinary Lidarr plan.
    _progress(ctx)
    if row.get('failures', 0) or row.get('force') or not plan.get('issues') or row.get('repairs'):
        _store(db, row, 'retry', now, row['issue'])
        db.save(job, 'new', 'Nach Neubewertung erneut alle Importbedingungen prüfen')
    else:
        _store(db, row, 'check', now, row['issue'])


def tick(db, api, ctx, now):
    """At most one due review per worker tick, with no total analysis deadline."""
    options = active(db)
    if (
        not options
        or not db.config['enabled']
        or not ctx['media_allowed']()
        or db.pending()
        or db.get('error')
        or db.get('imports25.run')
    ):
        return False
    previous = db.get(KEY + '.cursor', '')
    # Rotate through a bounded page so older deferrals cannot starve the rest.
    sql = """SELECT j.id,m.v FROM jobs j LEFT JOIN meta m ON m.k='pipeline46.case.'||j.id
           WHERE (j.status IN ('review','quarantine') OR (j.status='waiting'
           AND json_extract(j.data,'$.row.trackedDownloadState')='importFailed'))
           AND j.id>? ORDER BY j.id LIMIT 100"""
    keys = db.db.execute(sql, (previous,)).fetchall()
    if not keys and previous:
        keys = db.db.execute(sql, ('',)).fetchall()
    scope = _scope(db)
    for key, prior in keys:
        previous = key
        case = json.loads(prior) if prior else {}
        if case.get('scope') == scope:
            if case.get('state') == 'hold' and _rule(db, case) == 'hold' and not case.get('force'):
                continue
            if case.get('state') == 'manual' or case.get('next', 0) > now:
                continue
        job = db.job(key)
        if not _eligible(db, job):
            continue
        data = job['row']
        row = _new(db, key, 'queue', data.get('indexer') or data['downloadClient'], now)
        db.put(KEY + '.cursor', previous)
        try:
            _review_queue(db, api, ctx, job, row, options, now)
        except PROBE_ERRORS as exc:
            _store(db, row, 'check', now, _issue(exc))
        return True
    if previous != db.get(KEY + '.cursor', ''):
        db.put(KEY + '.cursor', previous)
    return False
