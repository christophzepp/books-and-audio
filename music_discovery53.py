"""Reviewed, album-only catalogue additions for the read-only music archive.

execute(ctx, db, api, row, *, approval=None) runs inside the operator's exclusive
music/database lock and fresh queue/media guard. Pass a Lidarr adapter, never
credentials. Preview returns state='ready' with 'approve'. Pass that value back
as approval for a *single* new album. A new artist is nested in the same POST.
An uncertain result must be reconciled in Lidarr, never automatically retried.
A creation neither selects another edition nor authorizes a file import.

row contains:
  source (relative archive path), sha (SHA-256), stamp (music_audio.stamp),
  artist (album artist), title (album), mbid (artist), gid (release group),
  ver (release), tid (release track), rec (recording), typ (secondary types),
  known=[Lidarr id, artist name] or None. Only new artists require explicit
  new_artist=mbid, quality and metadata (positive Lidarr profile IDs).
  proof53 is a verified release record from catalogue discovery, never an AI
  answer: {ver, gid, mbid, tid, rec, ms, artist, title, song, official: True}.
  Include track_artist and track_mbid for a separate performer (required for
  Various Artists). For an alternative official release add both original_ver
  and original_tid (empty string only for a missing original tag). This always
  requires the same embedded recording ID. Without a recording ID, only an
  exact release/track pair plus matching labels and duration can qualify.
"""
import hashlib
import os
from pathlib import Path
import re
import time

import mutagen

import discovery25_artist
import music22
import music_discovery
import music_lookup54
import music_pipeline46 as pipeline
import safety50
from library47_services import artist_rows
from music_archive44 import _source, _source_name
from music_audio import Review, digest, mounted, norm, relative
from music_lidarr import positive
from music_orphans40 import need, path_root
from music_pool44 import _metadata, _Reader
from music_recognition52 import normalize

ARCHIVE = Path('/music-archive')
VA = '89ad4ac3-39f7-470e-963a-56509c546377'
IDS = ('mbid', 'gid', 'ver', 'tid', 'rec')
TYPES = {'Compilation', 'Live', 'Soundtrack', 'DJ-mix', 'Mixtape/Street', 'Demo'}
ARTIST_FIELDS = ('id', 'artistName', 'foreignArtistId', 'path', 'qualityProfileId',
                 'metadataProfileId', 'monitored', 'monitorNewItems', 'tags',
                 'rootFolderPath', 'useAlbumArtistFolder')


def _uuid(value):
    need(type(value) is str and music_discovery.MBID.fullmatch(value) and value.strip('0-')
         and value == value.lower(), 'MusicBrainz-Kennung fehlt oder ist ungültig')
    return value


def _name(value):
    need(music_discovery.text(value, 240) == value and normalize(value), 'Ungültige Katalogbezeichnung')
    return value


def _validate(v):
    need(len({_uuid(v[k]) for k in IDS}) == len(IDS), 'Doppelte MusicBrainz-Kennungen')
    p = v['proof53']
    need(type(p) is dict and p.get('official') is True and all(p[k] == v[k] for k in IDS)
         and all(normalize(_name(p[k])) == normalize(_name(v[k])) for k in ('artist', 'title'))
         and _name(p['song']) and type(p['ms']) is int and 0 < p['ms'] < 86400000,
         'Offizieller Aufnahme- oder Ausgabenachweis widersprüchlich')
    need(not v.get('song') or normalize(_name(v['song'])) == normalize(p['song']),
         'Titel widerspricht der bestätigten Aufnahme')
    need((v.get('typ') is None or type(v['typ']) is list)
         and all(isinstance(x, str) and x in TYPES for x in (v.get('typ') or [])), 'Ausgabeart unklar')
    need(('track_artist' in p) == ('track_mbid' in p), 'Unvollständige Interpretenangabe')
    performer = _uuid(p.get('track_mbid', v['mbid']))
    name = _name(p.get('track_artist', v['artist']))
    need(performer != VA and normalize(name) not in
         {'variousartists', 'various', 'anonymous', 'unknown', 'unknownartist', 'noartist'}
         and (performer != v['mbid'] or normalize(name) == normalize(v['artist'])),
         'Interpret der Aufnahme unklar')
    need((v['mbid'] == VA) == (normalize(v['artist']) == 'variousartists'),
         'Sammelinterpret hat keine eindeutige Kennung')
    if v['known'] is None:
        need(v.get('new_artist') == v['mbid'] and positive(v['quality']) and positive(v['metadata']),
             'Neuanlage des Künstlers nicht bestätigt')
        artist = v['artist']
        need(not re.search(r'[\\/:*?"<>|]', artist) and not artist.startswith('.')
             and not artist.endswith('.') and len(os.fsencode(artist)) <= 255,
             'Künstlerordner nicht eindeutig')
    else:
        known = v['known']
        need(type(known) is list and len(known) == 2 and positive(known[0]) and known[1] == v['artist']
             and not v.get('new_artist'), 'Bekannter Künstler stimmt nicht überein')
    alt = 'original_ver' in v or 'original_tid' in v
    if 'Demo' in (v.get('typ') or []):
        need(not alt, 'Eine Demo erfordert die genaue Ausgabe')
    if alt:
        for k in ('original_ver', 'original_tid'):
            need(v[k] == '' or _uuid(v[k]), 'Ursprüngliche Ausgabe nicht eindeutig')
        need(v['original_ver'] != v['ver'] and v['original_tid'] != v['tid'],
             'Ausgabe und Titelposition nicht unabhängig')
    need(type(v['sha']) is str and re.fullmatch('[a-f0-9]{64}', v['sha'])
         and type(v['stamp']) is list and len(v['stamp']) == 6 and all(type(x) is int for x in v['stamp'])
         and v['stamp'][-1] == 1, 'Archivbeleg fehlt')
    return alt


def _authority(db):
    cfg = db.config
    options = pipeline.active(db) or {}
    need(cfg['enabled'] and cfg['recommendations'] and cfg['gate_confirmed'] and cfg['sole_owner']
         and options.get('catalogue') and pipeline.allowed(db, 'add') and pipeline.allowed(db, 'import')
         and not db.pending() and not db.get('imports25.run'), 'Kataloganlage oder Import gesperrt')
    return digest([cfg, options, db.get(pipeline.KEY), db.get('auto'), db.get('tested'), db.get('pause50')])


def _identifiers(stream, ext):
    """Also retain native IDs which Mutagen's easy/MP4 interface omits."""
    import music_wave53

    legacy = music_wave53.probe(stream) if ext == '.wav' else None
    stream.seek(0)
    tags = legacy.tags if legacy else mutagen.File(_Reader(stream, ext))
    result = {}
    labels = {'musicbrainztrackid': 'rec', 'musicbrainzrecordingid': 'rec',
              'musicbrainzalbumid': 'ver', 'musicbrainzreleasetrackid': 'tid',
              'musicbrainzreleasegroupid': 'gid', 'musicbrainzalbumartistid': 'mbid',
              'musicbrainzartistid': 'performer'}
    for key in tags:
        raw = str(key).casefold().removeprefix('txxx:').removeprefix('----:com.apple.itunes:')
        name = 'rec' if raw == 'ufid:http://musicbrainz.org' else labels.get(normalize(raw))
        if not name:
            continue
        field = tags[key]
        values = getattr(field, 'text', getattr(field, 'data', field))
        for value in values if isinstance(values, (tuple, list)) else [values]:
            code = (value.decode('ascii') if isinstance(value, bytes) else str(value)).strip().lower()
            if code:
                need(result.setdefault(name, _uuid(code)) == code, 'Mehrdeutige MusicBrainz-Angaben')
    return result


def _evidence(ctx, cfg, v, alternative):
    music22.require_window(ctx)
    file = _source_name(v['source'])
    ext = file.suffix.lower()
    sig = v['stamp']
    need(ext in ('.wav', '.mp3', '.flac', '.m4a', '.wma') and 0 < sig[2] <= min(2**31, cfg['max_mb']*1048576)
         and sig[3]/1e9 <= time.time()-cfg['quiet'], 'Archivformat, Dateigröße oder Ruhezeit prüfen')
    with _source(path_root(ARCHIVE), file, sig) as fd, os.fdopen(os.dup(fd), 'rb') as stream:
        need(hashlib.file_digest(stream, 'sha256').hexdigest() == v['sha'], 'Archivprüfsumme verändert')
        info = _metadata(stream, ext)
        need(not info['ambiguous'], 'Archivangaben nicht eindeutig')
        codes = _identifiers(stream, ext)
        if ext == '.mp3':
            from music_bitrate54 import quality_name
            quality_name(stream)
    t = info['tags']
    for label, key in [('trackid', 'rec'), ('albumid', 'ver'), ('releasetrackid', 'tid')]:
        code = t['musicbrainz_' + label].lower()
        if code:
            need(codes.setdefault(key, _uuid(code)) == code, 'Abweichende Aufnahme- oder Ausgabenkennung')
    p = v['proof53']
    performer = p.get('track_mbid', v['mbid'])
    artist = p.get('track_artist', v['artist'])
    need(abs(info['ms']-p['ms']) <= min(6500, max(2400, p['ms']*.02))
         and codes.get('performer', performer) == performer
         and (codes.get('performer') == performer or normalize(t['artist']) == normalize(artist)),
         'Interpret oder Länge der Aufnahme nicht bestätigt')
    if alternative:
        need(codes.get('rec') == v['rec'] and codes.get('ver', '') == v['original_ver']
             and codes.get('tid', '') == v['original_tid'], 'Alternativausgabe ohne identische Quellaufnahme')
    else:
        need(all(codes.get(k, v[k]) == v[k] for k in IDS), 'Katalog widerspricht den Archivkennungen')
        if not codes.get('rec'):
            need(codes.get('ver') == v['ver'] and codes.get('tid') == v['tid']
                 and normalize(t['title']) == normalize(p['song']) and normalize(t['album']) == normalize(v['title'])
                 and normalize(t['artist']) == normalize(artist)
                 and normalize(t['albumartist'] or t['artist']) == normalize(v['artist'])
                 and abs(info['ms'] - p['ms']) <= 2400, 'Ohne Aufnahme-ID ist die exakte Ausgabe erforderlich')
    terms = [v['title'], p['song'], t['title'], file.stem]
    need(not any(normalize(s) and any(normalize(s) in normalize(term) for term in terms)
                 for s in cfg['exclude']), 'Ausschlussfilter der Anwendung')
    return terms


def _fields(artist):
    return {k: artist.get(k) for k in ARTIST_FIELDS}


def _vacant(api, cfg, row):
    """Check all artists, including names and physical path collisions."""
    seen, existing, check, paths = set(), [], [], set()
    name = normalize(row['artist'])
    performer = row['proof53'].get('track_mbid', row['mbid'])
    catalogue = music_lookup54.select(api, {row['mbid'], performer}, row)
    for item in catalogue.artists if catalogue else artist_rows(api):
        key = positive(item['id'])
        need(key not in seen, 'Lidarr-Künstlerliste nicht eindeutig')
        seen.add(key)
        if item['foreignArtistId'] == row['mbid']:
            existing.append(item)
        else:
            need(name not in (normalize(item['artistName']), normalize(Path(item['path']).name)),
                 'Künstlername oder Pfad bereits vergeben')
            paths.add(norm(item['path']))
        if item['foreignArtistId'] in (row['mbid'], performer):
            need(not set(item.get('tags') or []) & set(cfg['protected_tags']), 'Künstler geschützt')
            check.append(key)
    known = row['known']
    need(len(existing) == int(bool(known)), 'Künstlerbestand geändert')
    library = path_root(mounted(music22.LIBRARY))
    current = None
    if known:
        a = existing[0]
        need([a['id'], a['artistName']] == known and norm(a['path']) not in paths,
             'Künstler geändert oder Ordner mehrfach zugewiesen')
        folder = library / relative(a['path'], cfg['library'])
        need(folder.resolve() == folder, 'Verlinkter Künstlerordner')
        if folder.exists():
            with os.scandir(folder) as entries:
                need(all(normalize(row['title']) not in _folder_names(item.name) for item in entries),
                     'Separater Albumordner vorhanden')
        albums = catalogue.albums if catalogue else api.get('album', artistId=a['id'])
        need(isinstance(albums, list) and all(
            item['artistId'] == a['id'] and item['foreignAlbumId'] != row['gid']
            and normalize(item['title']) != normalize(row['title'])
            and not any(r['foreignReleaseId'] == row['ver'] for r in item.get('releases', []))
            for item in albums), 'Albumname oder Ausgabe bereits vergeben')
        current = _fields(a)
    else:
        with os.scandir(library) as entries:
            need(all(normalize(item.name) != name for item in entries), 'Künstlerordner bereits vorhanden')
    if catalogue:
        # The local collision check includes every edition and track artist.
        return current
    for key in check:
        tracks = api.get('track', artistId=key)
        need(isinstance(tracks, list) and not any(
            t.get('foreignTrackId') == row['tid'] or
            t.get('foreignRecordingId') == row['rec'] and (t.get('trackFileId') or t.get('hasFile'))
            for t in tracks), 'Titelposition oder Aufnahme bereits vorhanden')
    return current


def _folder_names(name):
    """Include the common year-prefix and suffix naming templates."""
    return {normalize(name), normalize(re.sub(r'^\W*\d{4}\W+', '', name)),
            normalize(re.sub(r'\W+\d{4}\W*$', '', name))}


class _Catalogue:
    """Read adapter for the standard GUI preview with an exact release check."""
    def __init__(self, api, cfg, row):
        self.api, self.cfg, self.row = api, cfg, row
        self.artist = self.release = self.album = None

    def get(self, route, **params):
        if route == 'artist':
            self.artist = _vacant(self.api, self.cfg, self.row)
            return [self.artist] if self.artist else []
        data = self.api.get(route, **params)
        if route == 'album/lookup':
            v = self.row
            group = [a for a in data if a.get('foreignAlbumId') == v['gid']]
            need(len(group) == 1 and not group[0].get('id'), 'Album vorhanden oder mehrdeutig')
            a = self.album = group[0]
            who = a['artist']
            need(a['title'] == v['title'] and who['artistName'] == v['artist']
                 and who['foreignArtistId'] == v['mbid'] and a['albumType'] in ('Album', 'EP', 'Single')
                 and sorted(a.get('secondaryTypes') or []) == sorted(v.get('typ') or []),
                 'Albumgruppe oder Ausgabeart geändert')
            editions = [r for r in a['releases'] if r['foreignReleaseId'] == v['ver']]
            need(len(editions) == 1 and editions[0]['status'] == 'Official'
                 and positive(editions[0]['trackCount']), 'Offizielle Ausgabe nicht bestätigt')
            tracks = editions[0].get('tracks')
            if tracks:
                # Most Lidarr versions only return track counts during lookup.
                # If full tracks are available, reject any contradictory evidence.
                hits = [t for t in tracks if t.get('foreignTrackId') == v['tid']]
                need(len(tracks) == editions[0]['trackCount'] and len(hits) == 1
                     and hits[0]['foreignRecordingId'] == v['rec']
                     and normalize(hits[0]['title']) == normalize(v['proof53']['song'])
                     and not hits[0].get('hasFile') and not hits[0].get('trackFileId'),
                     'Titelposition in Lidarr nicht bestätigt')
            self.release = dict(release=v['ver'], tracks=editions[0]['trackCount'], status='Official',
                                no_artwork=a.get('images') == [])
        elif route == 'rootfolder':
            need(sum(1 for r in data if r.get('path') == self.cfg['library'] and r.get('accessible') is not False) == 1,
                 'Lidarr-Zielordner nicht verfügbar')
        return data


def _preview(db, api, v, terms):
    from imports23 import filter_reason

    client = _Catalogue(api, db.config, v)
    preview = music_discovery.lidarr_preview(client, db.config, dict(
        kind='album', term='lidarr:' + v['gid'], id=v['gid'], quality=v.get('quality'), metadata=v.get('metadata')))
    existing = client.artist
    need(not filter_reason(db.config, existing or {}, client.album, terms, client.release['tracks']),
         'Importregel schließt Ausgabe aus')
    who = dict(artistName=v['artist'], foreignArtistId=v['mbid'], rootFolderPath=db.config['library'])
    body = dict(title=v['title'], foreignAlbumId=v['gid'], artist=who, monitored=False,
                addOptions={'searchForNewAlbum': False})
    if existing:
        body['artistId'] = existing['id']
        who.update(id=existing['id'], qualityProfileId=existing['qualityProfileId'],
                   metadataProfileId=existing['metadataProfileId'])
    else:
        who.update(qualityProfileId=v['quality'], metadataProfileId=v['metadata'], monitored=False,
                   monitorNewItems='none', addOptions=dict(monitor='none', searchForMissingAlbums=False))
    need(preview['kind'] == 'album' and preview['newArtist'] is (not existing)
         and digest(preview['body']) == digest(body), 'Lidarr-Vorschau enthält unerwartete Optionen')
    return preview, client.release, existing


def _verify(api, cfg, row, aid, before):
    album = api.get('album/' + str(positive(aid)))
    need(album['id'] == aid and album['foreignAlbumId'] == row['gid']
         and album['title'] == row['title'] and album['monitored'] is False,
         'Angelegtes Album prüfen')
    artist = api.get('artist/' + str(positive(album['artistId'])))
    need(artist['id'] == album['artistId'] and artist['foreignArtistId'] == row['mbid']
         and artist['artistName'] == row['artist'], 'Angelegten Künstler prüfen')
    relative(artist['path'], cfg['library'])
    if before:
        need(before == _fields(artist), 'Künstlerprofil nach Anlage prüfen')
    else:
        need(artist['monitored'] is False and artist['monitorNewItems'] == 'none' and not artist.get('tags')
             and artist['qualityProfileId'] == row['quality'] and artist['metadataProfileId'] == row['metadata'],
             'Neues Künstlerprofil prüfen')
    return dict(aid=aid, arid=artist['id'], existing_artist_unchanged=bool(before),
                artist_monitored=artist['monitored'], monitor_new=artist.get('monitorNewItems'),
                artist_before=digest(before) if before else None, artist_after=digest(_fields(artist)))


def execute(ctx, db, api, row, *, approval=None):
    """See module docstring for row schema. Hold the operator lock and guard."""
    try:
        v = row
        alternative = _validate(v)
        rights = _authority(db)
        music22.require_window(ctx)
        safety50.library(db, ctx)
        cfg = db.config
        marker = 'discovery53.album.' + digest([cfg['url'], v['gid']])
        selection = marker + '.preview'
        need(not db.get(marker) and not db.get(pipeline.KEY + '.album.' + digest([cfg['url'], v['ver']])),
             'Album bereits übermittelt oder Rückmeldung ausstehend')
        api.check_idle()
        terms = _evidence(ctx, cfg, v, alternative)
        preview, release, artist = _preview(db, api, v, terms)
        token = digest([v, preview, release, artist, rights])
        old = 'discovery-add:' + digest([cfg, preview])
        need(not db.get(old), 'Kataloganlage bereits ausgelöst')
        common = dict(gid=v['gid'], mbid=v['mbid'], artist=v['artist'], title=v['title'],
                      new_artist=not artist, alternative=alternative, search_requested=False,
                      album_monitored=False, rights=rights)
        if approval is None:
            db.put(selection, token)
            return dict(common, state='ready', approve=token, profile_before=artist, release=release)
        need(approval == token == db.get(selection), 'Vorschau fehlt oder wurde geändert')
        api.check_idle()
        parts = {norm(x) for x in _source_name(v['source']).parts}
        need(all(type(x.get('albumId')) is int and x['albumId'] > 0
                 and norm(Path(x.get('outputPath') or x.get('title') or '').name) not in parts
                 and (x.get('album') or {}).get('foreignAlbumId') != v['gid']
                 for x in api.queue()), 'Lidarr-Warteschlange unklar oder Quelle belegt')
        safety50.library(db, ctx)
        need(_authority(db) == rights, 'Freigaben geändert')
        music22.require_window(ctx)
        # Reopen by descriptor after the network round-trips and check the full stamp.
        with _source(path_root(ARCHIVE), _source_name(v['source']), v['stamp']):
            pass
    except Review:
        raise
    except (OSError, KeyError, TypeError, ValueError, AttributeError, mutagen.MutagenError) as exc:
        raise Review('Archivbeleg oder Lidarr-Antwort unvollständig') from exc

    # Store in autocommit mode before transmission. Never replay a timeout or
    # mutate a pre-existing artist, release, queue entry or track.
    db.put(marker, dict(state='sending', approval=token, at=int(time.time())))
    db.put(old, 'sending')
    try:
        if release['no_artwork']:
            preview['body']['images'] = []
        saved = discovery25_artist.apply(api, ctx, cfg, preview)
        discovery25_artist.verify(preview, saved)
        result = _verify(api, cfg, v, saved['id'], artist)
        need(_authority(db) == rights, 'Freigaben nach Anlage prüfen')
        db.put(old, 'created')
        db.put(marker, dict(state='created', approval=token, at=int(time.time()), **result))
        return dict(common, state='created', edition_checked=release, rights_unchanged=True, **result)
    except Exception as exc:
        return dict(state='uncertain', gid=v['gid'], mbid=v['mbid'],
                    reason=str(exc)[:160] if isinstance(exc, Review) else type(exc).__name__)
