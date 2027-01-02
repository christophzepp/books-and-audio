"""Lidarr v1 and SABnzbd. Never clear a queue item as a side effect of import."""

from datetime import datetime
import json
import math
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import requests

from music_activation53 import intake_formats
from music_audio import IMPORT_AUDIO as AUDIO, RULE, Retry, Review, digest, norm, relative


def _epoch71(value):
    """Lidarr sends ISO-8601 dates. Never infer a timezone for an ambiguous date."""
    try:
        if isinstance(value, str):
            instant = datetime.fromisoformat(value.removesuffix('Z') + ('+00:00' if value.endswith('Z') else ''))
            if instant.tzinfo is None:
                raise ValueError
            value = instant.timestamp()
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError
        return value
    except (ValueError, OverflowError, OSError):
        raise Review('Lidarr-Zeitbeleg nicht eindeutig') from None


def command_evidence71(job, cmd):
    """Missing fields on older endpoints are allowed. Contradictions never are."""
    if (cmd.get('id') != job.get('command') or cmd.get('name', 'ManualImport') != 'ManualImport'):
        raise Review('Lidarr-Auftragskennung oder Auftragstyp weicht ab')
    expected = job.get('body') or {}
    actual = cmd.get('body')
    if actual is not None:
        if not isinstance(actual, dict) or any(
            key in actual and key in expected and actual[key] != expected[key]
            for key in ('name', 'importMode', 'replaceExistingFiles')
        ):
            raise Review('Lidarr-Auftrag entspricht nicht der Übermittlung')
        if 'files' in actual:
            def files(body):
                seq = body.get('files')
                if not isinstance(seq, list) or not seq or any(
                    not isinstance(item, dict) or not isinstance(item.get('path'), str) or not item['path']
                    for item in seq
                ):
                    raise Review('Unvollständige Lidarr-Dateiliste')
                result = {item['path']: item for item in seq}
                if len(result) != len(seq):
                    raise Review('Doppelte Lidarr-Dateipfade')
                return result
            original, received = files(expected), files(actual)
            if any(item.get('downloadId') not in (None, '', original.get(path, {}).get('downloadId'))
                   for path, item in received.items()):
                raise Review('Unerwartete Lidarr-Downloadverknüpfung')
            if original.keys() != received.keys() or any(
                key in item and key in original[path] and item[key] != original[path][key]
                for path, item in received.items()
                for key in ('albumId', 'artistId', 'albumReleaseId', 'trackIds', 'disableReleaseSwitching')
            ):
                raise Review('Lidarr-Dateien oder Ziel stimmen nicht mit dem Versand überein')
    # Preserve the order of every known clock reading. Allow second precision
    # and a small clock difference between containers, never a previous run.
    start = _epoch71(job['sent_at']) if job.get('sent_at') is not None else 0
    known = job.get('command_clock71') or {}
    for field in ('queued', 'started', 'ended'):
        value = cmd.get(field)
        if value is None:
            value = known.get(field)
        if value is None:
            continue
        observed = _epoch71(value)
        if field in known and abs(_epoch71(known[field]) - observed) > 2:
            raise Review('Lidarr-Auftragsliste und Detailzeit widersprechen sich')
        if observed + 2 < start or observed > time.time() + 2:
            raise Review('Lidarr-Auftragszeit widerspricht dem Versand')
        if field != 'ended':
            start = max(start, observed)
        else:
            return start, observed
    return start, time.time()


def _history71(event, bounds):
    if event.get('date') is None:
        return True
    when = _epoch71(event['date'])
    return bounds[0] - 2 <= when <= bounds[1] + 2


def origin(value):
    addr = urlsplit(value)
    if (
        addr.scheme not in ('http', 'https')
        or not addr.hostname
        or addr.username is not None
        or addr.password is not None
        or not 1 <= (addr.port or 80) <= 65535
        or addr.query
        or addr.fragment
        or '\\' in value
        or any(s == '..' for s in addr.path.split('/'))
        or re.search(r'[\s\x00-\x1f]', value)
        or len(value) > 400
    ):
        raise Review('Ungültige Dienstadresse')
    return value.rstrip('/')


def bound_secret(ctx, token, area, kind, url, *, user='', scope=''):
    """Also check the address and account of the request, including in-memory snapshots."""
    if isinstance(token, str) and token.startswith('ref74:'):
        from profile_links74 import unseal
        return unseal(ctx['ops'], token, expected=dict(area=area, kind=kind, url=origin(url),
                                                       user=user, scope=scope))
    return ctx['unseal'](token)


class MissingResource(RuntimeError):
    pass


def request(url, params, headers, data=None, method=None, auth=None, *, status_only=False, read_timeout=20):
    import care25_transport
    import music_limit62 as guard
    with requests.Session() as session:
        care25_transport.configure(session, readonly=not guard.applies(url) and data is None and method in (None, 'GET'))
        read_timeout = care25_transport.timeout(read_timeout)
        session.trust_env = False
        guard.before(url)
        with session.request(
            method or ('GET' if data is None else 'POST'),
            url,
            params=params,
            json=data,
            headers=headers,
            auth=auth,
            stream=True,
            allow_redirects=False,
            timeout=(4, read_timeout),
        ) as response:
            if guard.applies(url):
                guard.response(url, response.status_code, response.headers)
            if status_only:
                return response.status_code
            if response.status_code == 404:
                raise MissingResource('Dienst meldet HTTP 404')
            if response.status_code not in (200, 201, 202, 204):
                raise RuntimeError(f'Dienst meldet HTTP {response.status_code}')
            raw = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                raw.extend(chunk)
                if len(raw) > 6 * 1048576:
                    raise Review('API-Antwort zu groß für den begrenzten Arbeitsspeicher')
            return json.loads(raw) if raw else None


class Lidarr:
    def __init__(self, cfg, ctx):
        self.cfg = cfg
        self.ctx = ctx

    def get(self, route, **params):
        return self.call(route, params)

    def call(self, route, params=None, data=None):
        cfg = self.cfg
        timeout = cfg.get('imports24', {}).get('manual_timeout' if route=='manualimport' else 'timeout', 20)
        # Lidarr Cleaner lidarr_api.LidarrClient: distinct bounds for unavailable
        # hosts and server faults. Never replay a mutation or a TLS/auth error.
        rules = cfg.get('imports24', {})
        remaining = {k:rules.get(k, 0) for k in ('connect_retries','service_retries')}
        started = time.monotonic()
        while True:
            try:
                return request(
                    origin(cfg['url']) + '/api/v1/' + route,
                    params,
                    {'X-Api-Key': bound_secret(self.ctx, cfg['secret'], 'music', 'lidarr', cfg['url'])},
                    data,
                    **({'read_timeout': timeout} if timeout!=20 else {}),
                )
            except (requests.RequestException, RuntimeError) as exc:
                if data is not None or isinstance(exc, requests.exceptions.SSLError):
                    raise
                if isinstance(exc, (requests.ConnectionError, requests.ConnectTimeout)):
                    kind = 'connect_retries'
                elif isinstance(exc,requests.Timeout) or re.fullmatch(r'Dienst meldet HTTP (?:429|50[0234])',str(exc)):
                    kind = 'service_retries'
                else:
                    raise
                delay = rules.get('read_delay',1)
                if not remaining[kind] or time.monotonic() - started + delay > 90:
                    raise
                remaining[kind]-=1
                time.sleep(delay)
                if self.ctx.get('media_allowed') and not self.ctx['media_allowed']():
                    raise Review('Medienfenster vor der Wiederholung geschlossen.') from None

    def active_sab(self, row):
        cfg = self.cfg
        if row['downloadClient'] != cfg['client'] or not cfg['sab_url'] or not cfg['sab_secret']:
            raise Review('Kein bestätigtes SABnzbd-Profil für diesen Client')
        ident = row['downloadId']
        for mode in ('queue', 'history'):
            params = {
                'mode': mode,
                'nzo_ids': ident,
                'output': 'json',
                'apikey': bound_secret(self.ctx, cfg['sab_secret'], 'sab', 'sabnzbd', cfg['sab_url']),
            }
            slots = request(origin(cfg['sab_url']) + '/api', params, {})[mode]['slots']
            if not isinstance(slots, list):
                raise Review('Ungültige Antwort vom Downloadclient')
            matched = [s for s in slots if s.get('nzo_id') == ident]
            if mode == 'queue' and matched:
                raise Review('Downloadclient arbeitet noch')
            if mode == 'history':
                if (
                    len(matched) != 1
                    or matched[0].get('status') != 'Completed'
                    or matched[0].get('category') != cfg['category']
                    or matched[0].get('fail_message')
                ):
                    raise Review('Abschluss oder Kategorie in SABnzbd nicht bestätigt')
                path = matched[0].get('storage')
                if relative(path, cfg['sab_path']) != relative(row['outputPath'], cfg['inbox']):
                    raise Review('SABnzbd und Lidarr melden verschiedene Eingangsordner')

    def pages(self, route, **params):
        seen = set()
        for page in range(1, 21):
            response = self.get(route, page=page, pageSize=100, **params)
            records, total = response['records'], response['totalRecords']
            if not isinstance(records, list) or type(total) is not int or total < 0:
                raise Review('Dienst lieferte eine unvollständige Liste')
            for item in records:
                if item['id'] in seen:
                    raise Review('Liste hat sich während des Abrufs verändert')
                seen.add(item['id'])
                yield item
            if len(seen) == total:
                return
            if not records or len(seen) > total:
                break
        raise Review('Liste unvollständig oder zu lang')

    def queue(self):
        return list(
            self.pages(
                'queue',
                includeUnknownArtistItems='true',
                includeArtist='false',
                includeAlbum='false',
                sortKey='id',
                sortDirection='ascending',
            )
        )

    def album(self, row):
        album_id = row['albumId']
        if type(album_id) is not int or album_id <= 0:
            raise Review('Keine eindeutige Album-ID')
        album = self.get(f'album/{album_id}')
        active = [r for r in album['releases'] if r.get('monitored')]
        if len(active) != 1 or album['id'] != album_id or album['artistId'] != row['artistId']:
            raise Review('Ausgabe oder Künstler nicht eindeutig')
        release = active[0]
        tracks = self.get('track', albumReleaseId=release['id'])
        files = self.get('trackfile', albumId=album_id)
        if (
            len(tracks) != release['trackCount']
            or not tracks
            or len(tracks) > 500
            or len({t['id'] for t in tracks}) != len(tracks)
            or any(t['albumId'] != album_id for t in tracks)
        ):
            raise Review('Keine vollständige Trackliste für diese Ausgabe')
        return album, release, tracks, files

    def preview(self, row):
        return self.get(
            'manualimport',
            folder=row['outputPath'],
            artistId=row['artistId'],
            downloadId=row['downloadId'],
            filterExistingFiles='true',
            replaceExistingFiles='false',
        )

    @staticmethod
    def snapshot(album_info):
        album, release, tracks, files = album_info
        known = {f['id'] for f in files if f.get('path')}
        have = [t['title'] for t in tracks if t.get('hasFile') and t.get('trackFileId') in known]
        gaps = [t['title'] for t in tracks if not t.get('hasFile') or t.get('trackFileId') not in known]
        return dict(album=album['title'], release=release['id'], have=have, missing=gaps)

    def plan(self, row, entries, album_info=None):
        cfg = self.cfg
        album, release, tracks, files = album_info or self.album(row)
        histories = list(self.pages('history', downloadId=row['downloadId']))
        origins = [
            e
            for e in histories
            if e.get('eventType') == 'grabbed'
            and e.get('downloadId') == row['downloadId']
            and e.get('albumId') == album['id']
            and e.get('artistId') == row['artistId']
        ]
        artist = self.get(f'artist/{positive(row["artistId"])}')
        profile = self.get(f'qualityprofile/{positive(artist["qualityProfileId"])}')
        preview = self.preview(row)
        result = compare(cfg, row, entries, album, artist, release, tracks, files, preview, profile)
        from imports23 import inspect_plan

        inspect_plan(cfg, artist, album, preview, row, result)
        if not origins or any(
            e.get('albumId') != album['id'] for e in histories if e.get('eventType') == 'grabbed'
        ):
            result['issues'].append('Keine eindeutige Downloadhistorie')
        if set(artist.get('tags', [])) & set(cfg['protected_tags']):
            result['issues'].append('Geschützter Künstler')
        result['history'] = sorted(e['id'] for e in origins)
        result['revision'] = digest(
            [RULE, row['downloadId'], row['albumId'], row['outputPath'], entries, profile, result, cfg]
        )
        # Keep the pre-existing plan revision stable for approved jobs.
        if result.get('issues') and result.get('triage') == 'mapping':
            from music_queue60 import mapping_only
            result['independent60'] = (len(origins)==1 and
                sum(e.get('eventType')=='grabbed' for e in histories)==1 and
                not set(artist.get('tags', [])) & set(cfg['protected_tags']) and
                mapping_only(preview, result, row, entries, files))
        return result

    def commands(self):
        rows = self.get('command')
        if not isinstance(rows, list):
            raise Review('Aktive Aufträge nicht überprüfbar')
        return rows

    def check_idle(self):
        busy = False
        for command in self.commands():
            status = norm(command.get('status'))
            if status in ('started', 'queued'):
                busy = True
            elif status not in ('completed', 'failed', 'aborted', 'cancelled'):
                raise Review('Anderer Lidarr-Auftrag läuft')
        # Retry is still a hard stop. Only an unsubmitted automatic job can
        # schedule a fresh check within the existing per-profile retry budget.
        if busy:
            raise Retry('Anderer Lidarr-Auftrag läuft')

    def verify(self, job):
        """One confirmed event and one new file per track. HTTP success alone never counts."""
        row = job['row']
        plan = job['plan']
        cmd = self.get('command/' + str(positive(job['command'])))
        bounds = command_evidence71(job, cmd)
        if cmd['status'] != 'completed':
            if cmd['status'] in ('started', 'queued'):
                return False
            raise Review('Lidarr-Auftrag nicht erfolgreich abgeschlossen')
        _, release, tracks, files = self.album(row)
        if release['id'] != plan['release']:
            raise Review('Ausgabe seit der Übertragung geändert')
        history = list(self.pages('history', albumId=row['albumId']))
        mapped = {t['id']: t.get('trackFileId') for t in tracks}
        paths = {f['id']: f['path'] for f in files}
        receipt = {}
        timestamped = bool(job.get('sent_at') and (job.get('command_clock71') or
                           any(cmd.get(k) is not None for k in ('queued', 'started', 'ended'))))
        for item, submitted in zip(plan['actions'], job['body']['files'], strict=True):
            fid = mapped.get(item['track'])
            if not fid or fid not in paths or fid == item['old_id']:
                return False
            relative(paths[fid], self.cfg['library'])
            receipt[str(item['track'])] = {'id': fid, 'path': paths[fid]}
            events = [h for h in history if h.get('eventType') == 'trackFileImported'
                      and h.get('data', {}).get('droppedPath') == submitted['path']]
            if not events or not all(
                h.get('trackId') == item['track']
                and str(h.get('data', {}).get('fileId')) == str(fid)
                and h.get('albumId') == row['albumId']
                and h.get('data', {}).get('importedPath') == paths[fid]
                and _history71(h, bounds)
                for h in events
            ):
                return False
            timestamped = timestamped and all(h.get('date') is not None for h in events)
        if job.get('receipt') and receipt != job['receipt']:
            return False
        job['receipt'] = receipt
        job['time71'] = 'checked' if timestamped else 'partial'
        if plan.get('takeout_upgrade'):
            from imports24_upgrade import receipt as check_takeout

            check_takeout(self.cfg, job, release, tracks, files)
        if plan.get('reimport'):
            from music_metadata import check_library_receipt

            check_library_receipt(self.cfg, job)
        return True

    def recover(self, body, sent_at=None, *, job=None):
        expected = sorted(f['path'] for f in body['files'])
        matches = [
            c
            for c in self.commands()
            if c.get('name') == 'ManualImport'
            and sorted(f['path'] for f in c.get('body', {}).get('files', [])) == expected
        ]
        if len(matches) != 1:
            return None
        command_id = positive(matches[0]['id'])
        command_evidence71(dict(body=body, sent_at=sent_at, command=command_id), matches[0])
        if job is not None:
            job['command_clock71'] = {k: matches[0][k] for k in ('queued', 'started', 'ended')
                                      if matches[0].get(k) is not None}
        return command_id


def positive(x):
    if type(x) is not int or x <= 0:
        raise Review('Ungültige Dienst-ID')
    return x


def quality_id(q):
    return positive(q['quality']['id'])


def upgrade(profile, old, new):
    # Lidarr quality profile item order, including equivalence groups. Respect cutoff.
    ranks = {}
    cutoff = None
    for i, group in enumerate(profile['items']):
        if group.get('allowed') is not True:
            continue
        members = group.get('items') or [group]
        if group.get('id') and group['id'] == profile.get('cutoff'):
            cutoff = i
        for member in members:
            q = quality_id(member)
            ranks[q] = i
            if q == profile.get('cutoff'):
                cutoff = i
    if quality_id(new) not in ranks:
        raise Review('Qualität im aktuellen Profil nicht zugelassen')
    if not old:
        return True
    previous = ranks.get(quality_id(old))
    return (
        profile.get('upgradeAllowed') is True
        and previous is not None
        and cutoff is not None
        and previous < cutoff
        and previous < ranks[quality_id(new)]
    )


def compare(cfg, row, entries, album, artist, release, tracks, files, preview, profile):
    result = {
        'album': album['title'],
        'artist': artist['artistName'],
        'release': release['id'],
        'mbid': release.get('foreignReleaseId'),
        'group': album.get('foreignAlbumId'),
        'tracks': [],
        'incoming': [],
        'actions': [],
        'issues': [],
        'missing': [],
    }
    target = {positive(t['id']): t for t in tracks}
    existing = {positive(f['id']): f for f in files}
    names = {path for path in entries if Path(path).suffix.lower() in AUDIO}
    matched, seen = {}, set()
    if artist['id'] != row['artistId'] or not result['mbid'] or not result['group']:
        result['issues'].append('MusicBrainz-Ausgabe oder Künstler unklar')
    for item in preview:
        if item.get('additionalFile'):
            continue
        if item.get('path') in [f.get('path') for f in files]:
            continue  # existing library files included by Lidarr
        name = str(relative(item['path'], row['outputPath']))
        result['incoming'].append(name)
        try:
            if name in seen or name not in names or entries[name][2] != item['size']:
                raise Review('Pfad oder Dateigröße weicht ab')
            seen.add(name)
            if (
                item.get('downloadId') != row['downloadId']
                or item.get('albumReleaseId') != release['id']
                or (item.get('artist') or {}).get('id') != artist['id']
                or (item.get('album') or {}).get('id') != album['id']
            ):
                raise Review('Abweichende Ausgabe, Albumgruppe, Quelle oder Künstler')
            if len(item.get('tracks') or []) != 1 or item['tracks'][0].get('id') not in target:
                raise Review('Keine eindeutige Trackposition')
            t = target[item['tracks'][0]['id']]
            if t['id'] in matched:
                raise Review('Doppelte Trackposition')
            if not t.get('foreignRecordingId') or not t.get('foreignTrackId') or not t.get('duration'):
                raise Review('Fehlende Aufnahme-ID oder Laufzeit')
            if any(norm(term) in norm(name + ' ' + t['title']) for term in cfg['exclude']):
                raise Review('Vom automatischen Import ausgeschlossen')
            if Path(name).suffix[1:].lower() not in intake_formats(cfg):
                raise Review('Format nicht aktiviert')
            old = existing.get(t.get('trackFileId'))
            if bool(old) != bool(t.get('hasFile')) or bool(old) != bool(t.get('trackFileId')):
                raise Review('Bestehende Datei nicht verifizierbar')
            if old and not cfg['upgrades']:
                matched[t['id']] = 'behalten'
                continue
            if not upgrade(profile, old and old['quality'], item['quality']):
                matched[t['id']] = 'behalten'
                continue
            if item.get('rejections'):
                raise Review('Lidarr meldet einen Einwand gegen diese Aufnahme')
            if old:
                relative(old['path'], cfg['library'])
                if sum(t2.get('trackFileId') == old['id'] for t2 in tracks) != 1:
                    raise Review('Mehrere Tracks verwenden die alte Datei')
            tags = {
                'artist': artist['artistName'],
                'albumartist': artist['artistName'],
                'album': album['title'],
                'title': t['title'],
                'tracknumber': t['trackNumber'],
                'discnumber': str(t['mediumNumber']),
                'musicbrainz_albumid': result['mbid'],
                'musicbrainz_trackid': t['foreignRecordingId'],
                'musicbrainz_releasetrackid': t['foreignTrackId'],
            }
            item_plan = {
                'track': t['id'],
                'duration': t['duration'],
                'tags': tags,
                'file': name,
                'old_id': old['id'] if old else None,
                'old': old['path'] if old else '',
                'old_size': old['size'] if old else None,
                'old_quality': old['quality'] if old else None,
                'quality': item['quality'],
                'releaseGroup': item.get('releaseGroup') or '',
                'indexerFlags': item.get('indexerFlags') or 0,
            }
            result['actions'].append(item_plan)
            matched[t['id']] = 'Upgrade' if old else 'ergänzen'
        except Review as err:
            result['issues'].append(f'{name} – {err}')
    if seen != names:
        result['issues'].append('Dateiliste stimmt nicht mit der Vorschau überein')
    for t in tracks:
        state = matched.get(t['id'], 'vorhanden' if t.get('hasFile') else 'fehlt')
        if state == 'fehlt':
            result['missing'].append(t['title'])
        result['tracks'].append(
            {
                'track': t['id'],
                'disc': t['mediumNumber'],
                'number': t['trackNumber'],
                'title': t['title'],
                'status': state,
            }
        )
    result['actions'].sort(key=lambda a: a['track'])
    result['incoming'].sort()
    return result


def compare_audio(action, proof, cfg):
    tags, wanted = proof['tags'], action['tags']
    for k, expected in wanted.items():
        current = tags.get(k)
        if current:
            if k in ('discnumber', 'tracknumber'):
                if current.split('/')[0].lstrip('0') != str(expected).lstrip('0'):
                    raise Review('Abweichende Disc oder Trackposition')
            elif norm(current) != norm(expected):
                raise Review('Widersprüchliche Tags für ' + k)
    if not (
        tags.get('musicbrainz_albumid')
        and (tags.get('musicbrainz_releasetrackid') or tags.get('musicbrainz_trackid'))
    ):
        raise Review('Ausgabe und Aufnahme der Datei nicht durch MusicBrainz-IDs belegt')
    if abs(proof['samples'] / proof['rate'] * 1000 - action['duration']) > cfg['tolerance_ms']:
        raise Review('Laufzeit der Aufnahme weicht ab')
    if action.get('old_id') and not tags.get('musicbrainz_releasetrackid'):
        raise Review('Für ein Upgrade fehlt die exakte Track-ID')


def command(row, plan, paths):
    files = []
    for item, path in zip(plan['actions'], paths, strict=True):
        # Supplying DownloadId lets Lidarr remove the original download folder even
        # in copy mode. Link by unique work path + history + TrackFileId instead.
        files.append(
            {
                'path': path,
                'artistId': positive(row['artistId']),
                'albumId': positive(row['albumId']),
                'albumReleaseId': positive(plan['release']),
                'trackIds': [positive(item['track'])],
                'quality': item['quality'],
                'releaseGroup': item['releaseGroup'],
                'indexerFlags': item['indexerFlags'],
                'disableReleaseSwitching': True,
            }
        )
    if not files:
        raise Review('Keine freigegebenen Tracks')
    return {'name': 'ManualImport', 'files': files, 'importMode': 'copy', 'replaceExistingFiles': False}
