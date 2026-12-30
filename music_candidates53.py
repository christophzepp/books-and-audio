"""Cross-check archive suggestions against a read-only Lidarr reference catalogue.

Only the reference data may introduce new releases. Results are proposals for
music_discovery53, never writes. Re-resolve against the production catalogue
after a successful addition and before any audio is staged.
"""
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from music_archive52 import QUERY, versions
from music_brainz53 import valid
from music_recognition52 import normalize, parse_filename


def _db(path):
    db = sqlite3.connect(Path(path).resolve(strict=True).as_uri()+'?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('BEGIN')
    return db


def _ids(e, auxiliary):
    result = {}
    for key, name in [('rec','track'), ('tid','releasetrack'), ('ver','album'),
                      ('mbid','albumartist'), ('gid','releasegroup'), ('performer','artist')]:
        tag = 'musicbrainz_'+name+'id'
        extra = auxiliary.get(tag) or []
        if not isinstance(extra, list):
            extra = [extra]
        values = {str(v).lower() for v in [e['tags'].get(tag), *extra] if v}
        if len(values) > 1 or not all(map(valid, values)):
            return None
        result[key] = next(iter(values), '')
    return result


def _groups(db, ids):
    tracks = defaultdict(list)
    db.execute('CREATE TEMP TABLE wanted(id TEXT PRIMARY KEY)')
    db.executemany('INSERT INTO wanted VALUES(?)', ((x,) for x in ids if x))
    for row in db.execute(QUERY + """WHERE r.Status='Official' AND
            (t.ForeignRecordingId IN (SELECT id FROM wanted)
             OR t.ForeignTrackId IN (SELECT id FROM wanted))"""):
        tracks[row['rid']].append(dict(row))
    hits = defaultdict(dict)
    for rid, rows in tracks.items():
        count = db.execute("""SELECT count(*), count(distinct ForeignTrackId)
            FROM Tracks WHERE AlbumReleaseId=?""", (rid,)).fetchone()
        if not rows[0]['cnt'] or tuple(count) != (rows[0]['cnt'],)*2:
            continue
        meta = db.execute('SELECT SecondaryTypes FROM Albums WHERE Id=?',(rows[0]['aid'],)).fetchone()[0]
        try:
            raw = json.loads(meta or '[]')
        except (TypeError, ValueError):
            continue
        if not isinstance(raw, list):
            continue
        types = [x.get('name') if isinstance(x,dict) else x for x in raw]
        if not all(isinstance(x,str) and x.strip() for x in types) or len(types) != len(set(types)):
            continue
        for t in rows:
            if all(valid(t[k]) for k in ('rel','rec','ft','gid','artid')) and t['ms'] and not t['file']:
                for k in (t['rec'], t['ft']):
                    hits[k][t['tid']] = dict(t, types=types)
    return hits


def _check(e, h, ids, t, excludes):
    performer = t['tmid'] or t['artid']
    artist = t['tart'] or t['artist']
    title = normalize(t['title'])
    name = normalize(artist)
    tags = e['tags']
    if not name or not title or not valid(performer) or name in ('variousartists','unknown','anonymous'):
        return 'performer'
    if ids['performer'] and ids['performer'] != performer:
        return 'performer'
    if ids['rec'] and ids['rec'] != t['rec']:
        return 'recording'
    acoustic = set((h.get('acoustic') or {}).get('recordings') or [])
    if acoustic and acoustic != {t['rec']}:
        return 'acoustic'
    same = ids['ver'] == t['rel'] and ids['tid'] == t['ft']
    if not same and (not ids['rec'] or ids['ver'] == t['rel'] or ids['tid'] == t['ft']):
        return 'edition'
    if same and (ids['mbid'] not in ('',t['artid']) or ids['gid'] not in ('',t['gid'])):
        return 'edition'
    if abs(e['ms']-t['ms']) > min(6500,max(2400,.02*t['ms'])):
        return 'duration'
    terms = [t['title'],t['album'],tags.get('title'),Path(e['path']).stem]
    if any(normalize(x) and any(normalize(x) in normalize(term) for term in terms) for x in excludes):
        return 'excluded'
    if versions(tags.get('title'),Path(e['path']).stem, tags.get('album'),h.get('title')) != versions(t['title'], t['album']):
        return 'version'
    who, song = parse_filename(Path(e['path']).name)
    names = {normalize(v) for v in (h.get('artist'),*h.get('aliases',[]),*h.get('confirmed_aliases',[])) if v}
    if not (h.get('status')=='ok' and h.get('confidence',0)>=65 and name in names
            and title in {normalize(h.get('title')),normalize(song)}):
        return 'identity'
    if title != normalize(tags.get('title')) or name != normalize(tags.get('artist')):
        return 'labels'
    # A previous bulk tagger can have written a plausible but wrong MBID.
    # Require independent support from the original path or an acoustic match.
    if not acoustic and (name not in {normalize(who),normalize(e.get('folder'))}
                         and (len(name)<4 or name not in normalize(Path(e['path']).stem))):
        return 'path'
    return ''


def plan(live, reference, pairs, auxiliary, *, excludes, quality, metadata):
    """Yield per-file decisions. Existing albums and artists are never changed."""
    pairs = list(pairs)
    keys = {e['id']:_ids(e,auxiliary.get(e['id'],{})) for e,h in pairs}
    with closing(_db(reference)) as ref:
        hits = _groups(ref, {d[k] for d in keys.values() if d for k in ('rec','tid')})
    with closing(_db(live)) as db:
        artists = {x[0]:[x[1],x[2]] for x in db.execute('''SELECT m.ForeignArtistId,a.Id,m.Name
                   FROM Artists a JOIN ArtistMetadata m ON a.ArtistMetadataId=m.Id''')}
        groups = {r[0] for r in db.execute('SELECT ForeignAlbumId FROM Albums')}
        busy = set()
        titles = defaultdict(list)
        for t in db.execute(QUERY + 'WHERE t.TrackFileId>0'):
            busy.add(t['rec'])
            titles[t['tmid'] or t['artid'],normalize(t['title'])].append(t['ms'] or 0)
    for e,h in pairs:
        i = e['id']
        ids = keys[i]
        if not ids or e.get('ambiguous') or e.get('status')!='audio' or not e.get('ms'):
            yield i, 'ambiguous', None
            continue
        if ids['rec'] in busy:
            yield i, 'present', None
            continue
        candidates = sorted(hits.get(ids['rec'] or ids['tid'],{}).values(),
                            key=lambda t:(ids['tid']!=t['ft'],not t['active'],abs(t['ms']-e['ms']),t['ft']))
        reason = 'no_official_evidence'
        for t in candidates:
            if t['gid'] in groups:
                reason = 'local_group'
                continue
            if t['rec'] in busy or any(abs(ms-e['ms'])<=5000 for ms in titles[
                    t['tmid'] or t['artid'], normalize(t['title'])]):
                reason = 'present'
                break
            failure = _check(e,h,ids,t,excludes)
            if failure:
                if reason=='no_official_evidence':
                    reason=failure
                continue
            proof = dict(ver=t['rel'], gid=t['gid'], mbid=t['artid'], tid=t['ft'], rec=t['rec'],
                         ms=t['ms'], artist=t['artist'], title=t['album'], song=t['title'], official=True)
            row = dict(proof, source=e['path'], stamp=e['stamp'], sha=e['sha256'],
                       known=artists.get(t['artid']), typ=t['types'], proof53=proof)
            if t['tmid'] and t['tmid'] != t['artid']:
                proof.update(track_artist=t['tart'],track_mbid=t['tmid'])
            if ids['ver'] != t['rel']:
                row.update(original_ver=ids['ver'],original_tid=ids['tid'])
            if not row['known']:
                row.update(new_artist=t['artid'],quality=quality,metadata=metadata)
            yield i, 'preview', row
            break
        else:
            yield i, reason, None
            continue
        if reason=='present':
            yield i,reason,None



def execute(ctx, db, api, live, reference, entry, hint, auxiliary, *, quality, metadata,
            allow_new_artist=None, approval=None):
    """Rebuild, then preview or apply a single proposal under the music lock.

    The operator supplies two local read-only metadata snapshots. No external
    JSON is accepted as evidence of an official track or a free position.
    """
    import music_discovery53
    from music_orphans40 import need
    (_, reason, row), = plan(live,reference,[(entry,hint)],auxiliary,
                             quality=quality,metadata=metadata,excludes=db.config['exclude'])
    need(row is not None, 'Kataloganlage zurückgestellt ('+reason+')')
    need(row.get('new_artist') == allow_new_artist, 'Freigabe für neuen Künstler prüfen')
    return music_discovery53.execute(ctx,db,api,row,approval=approval)
