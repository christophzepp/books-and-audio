"""Read-only, resumable recognition of open files and Lidarr candidate discovery.

Input is music_pool44 inventory, optionally reduced to the outstanding records.
The JSONL results are hints. They cannot be fed directly to a write endpoint.
"""
import contextlib
import hashlib
import itertools
import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path

from music_archive44 import _source_name, _inactive
from music_audio import stamp, digest
from music_orphans40 import need, path_root, snapshot
from music_recognition52 import recognize, normalize, parse_filename, SUMMARY


def identify_page(ctx, root, entries, guard, *, names=False, openai_only=False, refresh=False):
    """Fingerprint only the requested files. Reject stale inventory, even on resume."""
    import imports25
    import music22
    import music_pipeline46 as pipeline

    root = path_root(root)
    with music22.database(ctx, False) as db:
        profile = pipeline.active(db) or {}
        need(db.config['enabled'] and profile.get('ai'), 'Musik und Erkennung aktivieren')
        if names:
            need(imports25.settings(db)['names_ai'], 'Dateinamen für KI freigeben')
    need(0 < len(entries) <= 64, 'Seitengröße prüfen')
    payload = []
    for row in entries:
        music22.require_window(ctx)
        rel = _source_name(row['path'])
        source = root / rel
        need(_inactive(rel, guard) and source.resolve(strict=True) == source and source.is_file()
             and stamp(source.stat()) == row['stamp'] and row['stamp'][-1] == 1
             and row['status'] == 'audio', 'Veränderte oder reservierte Quelle')
        tags = row.get('tags') or {}
        album_artist = tags.get('albumartist', '')
        folder = row.get('folder') or (rel.parent.parent.name if album_artist else rel.parent.name)
        if folder and folder not in rel.parts[:-1]:
            folder = ''
        payload.append(dict(id=row.get('id') or digest([str(rel), row['stamp']]),
                            root=root, rel=rel, signature=row['stamp'], duration=row['ms'],
                            sha256=row.get('sha256'), pcm=row.get('pcm'),
                            filename=rel.name if names else '', folder=folder if names else '',
                            artist=tags.get('artist') or album_artist, title=tags.get('title', ''),
                            album=tags.get('album', ''), recording=tags.get('musicbrainz_trackid', ''),
                            aliases=[album_artist] if album_artist else []))
    result = recognize(ctx, payload, openai_only=openai_only, refresh=refresh)
    return [dict(id=p['id'], path=str(p['rel']), stamp=p['signature'], result=result[p['id']])
            for p in payload]


def totals(results):
    counts = Counter()
    models = set()
    for entry in results:
        r = entry['result']
        fp = r.get('acoustic', {})
        counts['total'] += 1
        counts['samples'] += fp.get('status') in ('indexed', 'cached')
        counts['hits'] += bool(fp.get('matches') or fp.get('recordings'))
        counts['external'] += fp.get('external') in ('ok', 'cached')
        counts['external_errors'] += fp.get('external') in ('error', 'backoff')
        if r['status'] in ('ok', 'unknown') and r.get('model'):
            counts['answered'] += 1
            counts['unknown'] += r['status'] == 'unknown'
            counts['cached'] += bool(r.get('cached'))
            models.add(r['model'])
        else:
            counts['errors'] += 1
    return dict(counts, updated=int(time.time()), models=sorted(models))


def publish(ctx, results):
    import music22
    summary = totals(results)
    with music22.database(ctx) as db:
        db.put(SUMMARY, summary)
    return summary


def scan(args, ctx):
    """Flush each batch to a private NVMe output. No total-run deadline."""
    from music_archive44 import _lines
    from music_orphan_apply40 import operator_context
    root = path_root(args.root)
    for p in (args.inventory, args.out):
        need(p.is_absolute() and p.resolve() == p and not p.is_relative_to(root), 'Prüfpfade trennen')
    ctx = operator_context(args, ctx)
    source = (v for v in _lines(args.inventory, args.proof) if v.get('status') == 'audio')
    with args.out.open('x') as out:
        os.fchmod(out.fileno(), 0o600)
        while page := list(itertools.islice(source, 16)):
            guard = snapshot(args.guard, manual_proof=args.proof if args.manual_window else None)
            for record in identify_page(ctx, root, page, guard, names=args.names,
                                        openai_only=args.openai_only, refresh=args.refresh):
                out.write(json.dumps(record, ensure_ascii=False) + '\n')
            out.flush()
            os.fsync(out.fileno())
    with args.out.open() as inp:
        return publish(ctx, map(json.loads, inp))


QUERY = """SELECT t.Id tid,t.ForeignTrackId ft,t.ForeignRecordingId rec,t.Title title,
 t.TrackFileId file,t.Duration ms,t.MediumNumber disc,t.TrackNumber pos,t.AbsoluteTrackNumber num,
 r.Id rid,r.ForeignReleaseId rel,r.Status state,r.Monitored active,r.TrackCount cnt,
 a.Id aid,a.ForeignAlbumId gid,a.Title album,a.AlbumType typ,a.Monitored am,a.AnyReleaseOk anyrel,
 ar.Id arid, m.Name artist,m.ForeignArtistId artid,tm.Name tart,tm.ForeignArtistId tmid
 FROM Tracks t JOIN AlbumReleases r ON r.Id=t.AlbumReleaseId JOIN Albums a ON a.Id=r.AlbumId
 JOIN ArtistMetadata m ON m.Id=a.ArtistMetadataId JOIN Artists ar ON ar.ArtistMetadataId=m.Id
 LEFT JOIN ArtistMetadata tm ON tm.Id=t.ArtistMetadataId """


def forms(entry, hint):
    tags = entry.get('tags') or {}
    fix = hint.get('correction69')
    if fix:
        return {normalize(fix['artist'])}, {normalize(fix['title'])}
    artist, title = parse_filename(Path(entry['path']).name)
    artists = {normalize(v) for v in (artist, entry.get('folder'), tags.get('artist'), tags.get('albumartist'),
                                     *hint.get('confirmed_aliases', [])) if v}
    titles = {normalize(v) for v in (title, tags.get('title')) if v}
    return artists, titles


_VERSION = re.compile(r'(?i)\b(live|unplugged|akustik|acoustic|demo|remix|bootleg|karaoke|instrumental|coverversion|concert|extended|rework|radio edit|reprise)\b')


def versions(*fields):
    return set(_VERSION.findall(' '.join(str(v or '') for v in fields).lower().replace('_', ' ')))


def identity_matches(tags, track, recordings):
    """Explicit MusicBrainz IDs and an acoustic attribution must agree for both intake paths."""
    return (not recordings or recordings == {track['rec']}) and all(
        not tags.get(tag) or tags[tag] == track.get(field)
        for tag, field in (('musicbrainz_trackid', 'rec'), ('musicbrainz_albumid', 'rel'),
                           ('musicbrainz_releasetrackid', 'ft'), ('musicbrainz_releasegroupid', 'gid')))


def artist_names(value):
    from music_audio import norm
    text = norm(value)
    return {normalize(text), normalize(re.split(r', | feat[.]? | featuring | x ', text, 1)[0])} - {''}


def corroborates(tags, hint, artist, title, *, fix=None):
    """Missing tags are neutral. Only a source-bound correction can supersede an explicit tag."""
    fix = fix or {}
    name = fix.get('artist') or tags.get('artist') or tags.get('albumartist')
    names = artist_names(name)
    if not fix:
        names.update(normalize(v) for v in (hint.get('local66') or {}).get('aliases', ()) if v)
        if tags.get('artist'):
            names.update(normalize(v) for v in hint.get('artist_aliases72', ()) if v)
        if not names:
            names.update(normalize(v) for v in hint.get('confirmed_aliases', ()) if v)
    label = normalize(fix.get('title') or tags.get('title'))
    return (not label or label == title) and (not names or artist in names)


def resolve_one(entry, hint, candidates, occupied, reserved, excludes):
    """Require corroboration. A model or one shared intro is never sufficient."""
    tags = entry.get('tags') or {}
    artists, titles = forms(entry, hint)
    original = tags.get('musicbrainz_trackid')
    musical = set((hint.get('acoustic') or {}).get('recordings') or ())
    model = hint.get('status') == 'ok' and hint.get('confidence', 0) >= 65
    model_artists = {normalize(v) for v in [hint.get('artist'), *hint.get('aliases', [])] if v}
    model_title = normalize(hint.get('title'))
    proposals = []
    matches = set()
    present = False
    conflict = False
    fix = hint.get('correction69') or (hint.get('local66') or {}).get('fix') or {}
    markers = versions(Path(entry['path']).stem, tags.get('title'), tags.get('album'), hint.get('title'),
                       fix.get('title'))
    for t in candidates:
        title = normalize(t['title'])
        artist = normalize(t['tart'] or t['artist'])
        if not title or not artist or artist in ('variousartists','unknown','anonymous'):
            continue
        direct = title in titles and artist in artists
        supported = model and title == model_title and artist in model_artists
        by_sound = t['rec'] in musical and bool(t['rec'])
        original_id = bool(original and original == t['rec'])
        if not (original_id or supported or direct or by_sound):
            continue
        delta = abs(t['ms'] - entry['ms']) if t.get('ms') else 10**8
        compatible = (identity_matches(tags, t, musical)
                      and corroborates(tags, hint, artist, title, fix=fix)
                      and markers == versions(t['title'], t['album'], t.get('edition')))
        if t['file'] or t['rec'] in occupied:
            # A different recording on a live album does not occupy a studio slot.
            if compatible:
                present |= original_id or by_sound or ((direct or supported) and delta <= 5000)
            elif original_id or by_sound or (direct and supported):
                conflict = True
            continue
        if t['aid'] in reserved or not t['active'] or t['state'] != 'Official':
            continue
        if not all(t.get(k) for k in ('tid','ft','rec','rel','arid','aid','rid','gid','artid')):
            continue
        if delta > min(6500, max(2400, entry['ms'] * 0.02)):
            continue
        if any(normalize(s) and normalize(s) in normalize(' '.join([t['title'],t['album'],tags.get('title') or '']))
               for s in excludes):
            continue
        if compatible and len(matches) < 30:
            matches.add(t['rec'])
        consistent = compatible and (not fix or direct)
        agree = (direct and supported and delta <= 2400) or (by_sound and len(musical)==1 and (supported or direct))
        exact = bool(consistent and (original_id and (direct or supported) or agree)
                     and not entry.get('ambiguous') and (not musical or by_sound))
        score = (exact, original_id, by_sound, tags.get('musicbrainz_albumid') == t['rel'],
                 normalize(t['album']) == normalize(tags.get('album')), -delta, -t['tid'])
        proposals.append((score, t))
    if present:
        return dict(state='present')
    if not proposals:
        return dict(state='review' if conflict else 'unresolved')
    proposals.sort(key=lambda p: p[0], reverse=True)
    best, track = proposals[0]
    # Conflicting recording IDs and album versions remain review-only.
    state = 'candidate' if best[0] and (len(matches) == 1 or best[1]) else 'review'
    return dict(state=state, target=track, alternatives=len(matches), delta=abs(track['ms']-entry['ms']))


def resolve(catalog, pairs, reserved=(), excludes=()):
    """One indexed batch join against a read-only music_catalog43 snapshot."""
    pairs = list(pairs)
    keys = set()
    recs = set()
    for entry, hint in pairs:
        keys.update(forms(entry, hint)[1])
        keys.add(normalize(hint.get('title')))
        recs.update(hint.get('acoustic', {}).get('recordings', []))
        recs.add((entry.get('tags') or {}).get('musicbrainz_trackid'))
    keys.discard('')
    recs = {v for v in recs if v}
    by_title, by_recording = defaultdict(list), defaultdict(list)
    with contextlib.closing(sqlite3.connect(Path(catalog).as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        occupied = {t[0] for t in db.execute('SELECT DISTINCT ForeignRecordingId FROM Tracks WHERE TrackFileId>0')}
        # Normalize the titles once per catalogue, not once per input.
        db.execute('CREATE TEMP TABLE shortlist (id INTEGER PRIMARY KEY)')
        hits = ((row[0],) for row in db.execute('SELECT Id,Title,ForeignRecordingId FROM Tracks')
                if row[2] in recs or normalize(row[1]) in keys)
        db.executemany('INSERT INTO shortlist VALUES(?)', hits)
        query = QUERY.replace("SELECT ", "SELECT r.Title edition,", 1)
        for t in db.execute(query+'WHERE t.Id IN (SELECT id FROM shortlist) AND (r.Monitored=1 OR t.TrackFileId>0)'):
            row = dict(t)
            by_title[normalize(t['title'])].append(row)
            if t['rec'] in recs:
                by_recording[t['rec']].append(row)
    for entry, hint in pairs:
        found = {}
        for title in forms(entry,hint)[1] | {normalize(hint.get('title'))}:
            for t in by_title.get(title, []):
                found[t['tid']] = t
        for rec in [*hint.get('acoustic',{}).get('recordings', []), (entry.get('tags') or {}).get('musicbrainz_trackid')]:
            for t in by_recording.get(rec, []):
                found[t['tid']] = t
        yield resolve_one(entry,hint,found.values(),occupied,reserved,excludes)



def compare(args, ctx):
    import music22
    from music_archive44 import _lines
    guard = snapshot(args.guard, 600)
    with music22.database(ctx, False) as db:
        exclusions = db.config['exclude']
    source = (v for v in _lines(args.inventory, args.proof) if v.get('status') == 'audio')
    pairs = []
    for row, item in zip(source, _lines(args.hints, args.hint_proof), strict=True):
        need(row['path'] == item['path'] and row['stamp'] == item['stamp'], 'Abweichende Archivzeile')
        pairs.append((row, item['result']))
    counts = Counter()
    with args.out.open('x') as out:
        os.fchmod(out.fileno(), 0o600)
        for (row, hint), match in zip(pairs, resolve(args.catalog, pairs, guard['albums'], exclusions), strict=True):
            counts[match['state']] += 1
            out.write(json.dumps(dict(path=row['path'], stamp=row['stamp'], match=match))+'\n')
        out.flush()
        os.fsync(out.fileno())
    return dict(counts)
