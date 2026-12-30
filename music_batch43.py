"""Select only fresh, independent album groups from the expanded NVMe scan."""
import argparse
from collections import Counter, defaultdict
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import time

from music_activation53 import intake_formats
import music_orphans40 as ba
from music_orphans40 import check_folder, need, norm, opened, position, stamp, Review

OPTIONS = dict(collections=True, variations=True, fingerprints=True, repairs=True)


def validate(options):
    need(type(options) is dict and options.keys() == OPTIONS.keys()
         and all(type(v) is bool for v in options.values()), 'Alle vier Importoptionen angeben')
    return options.copy()


def policy(db):
    return validate(db.get('options43', OPTIONS))


def collection_inventory(root, folder):
    # A wider read-only envelope for batches. The per-album write limits still apply.
    entries = ba.inventory(root, folder, dict(ba.LIMITS, max_tracks=4096, max_mb=131072),
                           allow_empty=True, collections=True)
    # A large companion disc image is not an audio input. Still pin its
    # identity and reject links, unfinished downloads and path changes.
    need(all(v[-1] == 1 and (Path(name).suffix.lower() not in ba.IMPORT_AUDIO or v[2] <= 2**31)
             for name, v in entries.items()), 'Große Audiodatei oder verknüpfte Datei')
    return entries


def id3_values(tag):
    """Keep the two tag sets independent. Never fill gaps from the prefix."""
    result = {}

    def field(name, values):
        values = [str(v).strip() for v in values if str(v).strip()]
        if values:
            need(len(values)==1 and name not in result, 'Mehrdeutige ID3-Tags')
            result[name] = values[0]

    for key, frame in [('artist','TPE1'),('albumartist','TPE2'),('title','TIT2'),
                       ('album','TALB'),('tracknumber','TRCK'),('discnumber','TPOS')]:
        field(key, [x for f in tag.getall(frame) for x in f.text])
    keys={'musicbrainz album id':'musicbrainz_albumid',
          'musicbrainz release track id':'musicbrainz_releasetrackid',
          'musicbrainz track id':'musicbrainz_trackid',
          'musicbrainz recording id':'musicbrainz_trackid'}
    for frame in tag.getall('TXXX'):
        key=keys.get(norm(frame.desc))
        if key:
            field(key,frame.text)
    for frame in tag.getall('UFID'):
        if 'musicbrainz.org' in norm(frame.owner):
            field('musicbrainz_trackid',[frame.data.decode('ascii')])
    return result


def recovered(root, rel, signature, index, guard):
    """Only one bounded ID3 prefix directly followed by a native FLAC stream."""
    from mutagen.flac import FLAC
    from mutagen.id3 import ID3
    need(rel.suffix.lower()=='.flac' and signature[-1]==1 and 42<signature[2]<=2**31
         and ba.header(root,rel,signature)=='after_id3_flac','Kein FLAC mit ID3-Vorspann')
    with opened(root,rel) as fd:
        need(stamp(os.fstat(fd))==signature,'Datei geändert')
        with os.fdopen(os.dup(fd),'rb') as src:
            header=src.read(10)
            need(len(header)==10 and header[:3]==b'ID3' and not any(b&128 for b in header[6:]),
                 'Ungültiger Vorspann')
            size=sum(b<<shift for b,shift in zip(header[6:],(21,14,7,0)))
            need(0<size<=8*1024**2 and not (header[3]==4 and header[5]&16),
                 'ID3-Länge oder Nachspann unklar')
            src.seek(10+size)
            need(src.read(4)==b'fLaC','Mehrfacher oder ungültiger Vorspann')
            src.seek(0)
            audio=FLAC(src)
            need(audio.info and 0<audio.info.length<86400 and audio.info.total_samples
                 and audio.info.md5_signature,'FLAC-Nachweis unvollständig')
            ms=round(audio.info.length*1000)
            tags={}
            for key in ba.TAGS:
                values=audio.get(key,[])
                need(len(values)<=1 and all(len(str(v))<=512 for v in values),
                     'Mehrdeutige Metadaten')
                tags[key]=str(values[0]).strip() if values else ''
            need(all(tags[k] for k in ('artist','album','title')) and
                 (tags['tracknumber'] or tags['musicbrainz_releasetrackid']),
                 'Unvollständige Trackdaten')
            src.seek(0)
            prior=id3_values(ID3(src,load_v1=False))
        need(stamp(os.fstat(fd))==signature,'Datei während Prüfung geändert')
    match=ba.match(index,tags,ms,signature[2],guard)
    target=match.get('target') if match['action'] in ('candidate','occupied') else {}
    fields=dict(artist='artist',albumartist='artist',album='album',title='title',
                tracknumber='number',discnumber='disc',musicbrainz_albumid='mbrelease',
                musicbrainz_trackid='recording',musicbrainz_releasetrackid='mbtrack')
    for key,value in prior.items():
        convert=position if key in ('tracknumber','discnumber') else norm
        expected=[x for x in (tags[key], target.get(fields[key])) if x]
        need(expected and convert(value) and all(convert(value)==convert(v) for v in expected),
             'ID3-Widerspruch')
    return dict(tags=tags,ms=ms,recovered43='id3_flac',**match)



def read_rows(manifest, proof):
    import hashlib
    need(manifest.is_file() and not manifest.is_symlink(), 'Bestandsliste fehlt')
    with manifest.open('rb') as f:
        start = stamp(os.fstat(f.fileno()))
        need(hashlib.file_digest(f, 'sha256').hexdigest() == proof, 'Bestandsliste geändert')
        f.seek(0)
        seen = set()
        for raw in f:
            need(len(raw) <= 16 * 1024**2, 'Teilbestand zu groß')
            row = json.loads(raw)
            folder = check_folder(row['folder'])
            need(folder not in seen and stamp(os.fstat(f.fileno())) == start, 'Bestandsliste nicht eindeutig')
            seen.add(folder)
            yield row


def groups(doc):
    by_album = defaultdict(list)
    for item in doc.get('files', []):
        if item['action'] == 'candidate':
            by_album[item['target']['albumId']].append(item)
    return by_album


def reason(doc, items, cfg, options, guard, db):
    """Only narrow a proposal. All original live gates still run on submission."""
    folder = doc['folder']
    first = items[0]['target']
    aid = first['albumId']
    if folder not in guard['scope'] or norm(folder) in guard['active'] or aid in guard['albums']:
        return 'active'
    if (doc.get('collection43') or len(doc.get('album_groups43', [])) > 1) and not options['collections']:
        return 'collection_off'
    if not options['variations'] and any(x.get('original_action','candidate')!='candidate' for x in items):
        return 'variations_off'
    if len(items) > cfg['max_tracks'] or sum(doc['entries'][x['path']][2] for x in items) > cfg['max_mb']*1048576:
        return 'limit'
    tids = set()
    for x in items:
        t = x['target']
        if (t['track'] in tids or t['release'] != first['release'] or t['artistId'] != first['artistId']
                or norm(t['status']) != 'official' or t['file'] or t['path']
                or not ba.compatible(x['tags'], x['ms'], t, min(2000,cfg['tolerance_ms']))):
            return 'conflict'
        tids.add(t['track'])
        terms = norm(' '.join([t['title'],t['album'],x['path'],x['tags'].get('album',''),
                               x['tags'].get('title',''),t.get('match43',{}).get('release_title','')]))
        if (Path(x['path']).suffix.lower()[1:] not in intake_formats(cfg)
                or any(norm(term) in terms for term in cfg['exclude'])):
            return 'filter'
    rows = db.execute("""SELECT t.Id FROM Tracks t JOIN AlbumReleases r ON t.AlbumReleaseId=r.Id
        WHERE r.Id=? AND r.AlbumId=? AND r.Monitored=1 AND coalesce(t.TrackFileId,0)=0 LIMIT 501""",
        (first['release'],aid)).fetchall()
    free = {r[0] for r in rows}
    if not tids <= free or len(free) > 500:
        return 'stale'
    if tids != free:
        # Never synthesize missing identifiers to get past a partial-album rejection.
        if any(x['target'].get('match43') or not all(x['tags'].get(k) for k in
                ('musicbrainz_albumid','musicbrainz_trackid','musicbrainz_releasetrackid')) for x in items):
            return 'partial'
    return ''


def paths(items, folder):
    return [str(Path(folder) / ba.relative('/'+item['path'], '/')) for item in items]


def plan(args, cfg, options, *, recognition=None):
    """Prepare a pinned subset on the NVMe. No writes to the library or the catalogue."""
    from music_fingerprint43 import Fingerprints
    root = ba.path_root(args.root)
    guard = ba.snapshot(args.guard, 600)
    validate(options)
    need(args.catalog.is_file() and not args.catalog.is_symlink(), 'Katalogkopie fehlt')
    for p in (args.out,args.report,args.cache):
        need(not p.resolve().is_relative_to(root) and not p.is_symlink(), 'Separaten Arbeitsbereich verwenden')
    need(len({p.resolve() for p in (args.cache,args.out,args.report,args.manifest,args.catalog,args.guard)}) == 6,
         'Eingaben, Ausgaben und Cache trennen')
    proposed, rejected, recordings, seen = {}, {}, {}, set()
    counts = Counter()
    album_counts = Counter()
    refresh = time.monotonic()
    hits = []
    with contextlib.ExitStack() as stack:
        db = stack.enter_context(contextlib.closing(sqlite3.connect(
            args.catalog.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)))
        db.execute('PRAGMA trusted_schema=OFF')
        fp = stack.enter_context(Fingerprints(args.cache)) if options['fingerprints'] else None
        report = stack.enter_context(args.report.open('x'))
        if fp:
            # Previously assigned copies are only local comparison references.
            # Do not open the media library to build an index.
            for doc in read_rows(args.manifest, args.proof):
                if doc.get('status')!='scanned':
                    continue
                folder = doc['folder']
                for item in doc['files']:
                    if item['action'] not in ('occupied','existing_recording'):
                        continue
                    if time.monotonic() >= refresh:
                        guard = ba.snapshot(args.guard,600)
                        refresh = time.monotonic()+30
                    if (item.get('target') or {}).get('albumId') in guard['albums']:
                        continue
                    try:
                        fp.observe(root, Path(folder)/ba.relative('/'+item['path'],'/'),
                                   doc['entries'][item['path']], item['ms'], guard=guard)
                        counts['samples'] += 1
                    except (Review,OSError):
                        counts['reference_unavailable'] += 1
        for doc in read_rows(args.manifest, args.proof):
            counts['folders'] += 1
            if doc.get('status')!='scanned':
                counts['skipped'] += 1
                ba.write_line(report, dict(folder=doc['folder'],status=doc['status']))
                continue
            need(doc.get('expanded43') is True, 'Erweiterte Prüfung erforderlich')
            folder = doc['folder']
            counts['tracks'] += len(doc['files'])
            if recognition:
                from music_routes52 import detached
                from music_batch import check_window
                ctx, prefs = recognition
                for hint in detached(ctx, prefs, doc, db, args.guard, root=root,
                                     checkpoint=lambda: check_window(ctx)):
                    counts['identity_' + hint['identity52']['status']] += 1
                    ba.write_line(report, hint)
            for row in doc.get('album_groups43', []):
                counts['albums'] += 1
                album_counts[row['status']] += 1
                ba.write_line(report, dict(folder=folder,group=row))
            for aid, items in groups(doc).items():
                key = (folder,aid)
                reason_code = reason(doc, items, cfg, options, guard, db)
                if reason_code:
                    rejected[key] = reason_code
                    continue
                proposed[key] = len(items)
                counts['proposed'] += len(items)
                for item, name in zip(items, paths(items,folder), strict=True):
                    need(name not in seen, 'Quelldatei mehrfach ausgewählt')
                    seen.add(name)
                    recording = item['target']['recording']
                    if recording in recordings:
                        rejected[key] = rejected[recordings[recording]] = 'recording_collision'
                    recordings[recording] = key
                    if not fp:
                        continue
                    if time.monotonic() >= refresh:
                        guard = ba.snapshot(args.guard, 600)
                        refresh = time.monotonic()+30
                    try:
                        need(aid not in guard['albums'], 'Album in der Warteschlange')
                        evidence = fp.observe(root, Path(name), doc['entries'][item['path']], item['ms'], guard=guard)
                    except (Review,OSError):
                        counts['sample_failed'] += 1
                        # An unknown sample cannot authorize a match. Keep it for review.
                        rejected[key] = 'sample_failed'
                        continue
                    counts['samples'] += 1
                    if evidence['matches']:
                        ba.write_line(report,dict(folder=folder,path=item['path'],matches=evidence['matches']))
                        hits.extend((key,recording,hit) for hit in evidence['matches'])
        # Compare *after* collecting all candidates so order cannot decide which file wins.
        mapping = {}
        for doc in read_rows(args.manifest, args.proof):
            if doc.get('status')!='scanned':
                continue
            for item in doc.get('files',[]):
                if item['action']=='existing_recording':
                    mapping[paths([item],doc['folder'])[0]] = (None,None,'existing_recording')
                if item['action'] in ('candidate','occupied','existing_recording') and item.get('target'):
                    t = item['target']
                    mapping[paths([item],doc['folder'])[0]] = ((doc['folder'],t['albumId']),t['recording'],item['action'])
        for key, recording, hit in hits:
            if hit['path'] not in mapping:
                continue
            other, another, status = mapping[hit['path']]
            if another!=recording or status!='candidate':
                rejected[key] = 'fingerprint_conflict'
                if other in proposed:
                    rejected[other] = 'fingerprint_conflict'
                counts['conflicts'] += 1
        guard = ba.snapshot(args.guard, 600)
        with args.out.open('x') as out:
            for doc in read_rows(args.manifest, args.proof):
                folder = doc['folder']
                if doc.get('status')!='scanned':
                    continue
                chosen = []
                for aid, items in groups(doc).items():
                    key = (folder,aid)
                    need(key in rejected or key in proposed, 'Auswahl nicht vollständig geprüft')
                    if key not in rejected:
                        check = reason(doc,items,cfg,options,guard,db)
                        if check:
                            rejected[key] = check
                    status = rejected.get(key, 'selected')
                    ba.write_line(report,dict(folder=folder,album=aid,tracks=len(items),decision=status))
                    counts['sample_failed_groups' if status=='sample_failed' else status] += 1
                    if status=='selected':
                        chosen.extend(items)
                if chosen:
                    counts['candidates'] += len(chosen)
                    ba.write_line(out,dict(folder=folder, directory=doc['directory'], entries=doc['entries'],
                        collection43=doc.get('collection43',False), expanded43=True, selection43=args.proof,
                        policy43=options, config43=ba.digest(cfg), files=chosen, status='scanned'))
            os.fsync(out.fileno())
        os.fsync(report.fileno())
    return dict(counts=dict(counts),albums=dict(album_counts),proof=ba.manifest_hash(args.out),scan=args.proof)


def review_summary(advice, proof, scan):
    from music_advice43 import SCHEMA
    need(advice.is_file() and not advice.is_symlink() and proof and scan and
         ba.manifest_hash(advice)==proof, 'KI-Bericht wurde geändert')
    rows = {}
    with advice.open() as f:
        for line in f:
            row = json.loads(line)
            need(row.get('schema')==SCHEMA and row.get('scan')==scan and row.get('review_only') is True
                 and row.get('status') in ('held','suggestion','uncertain'), 'KI-Bericht gehört zu anderem Lauf')
            key = row['key'] if 'identity52' in row else (row['folder'],row['albumId'],row['artist'],row['album'])
            rows[key] = row
    need(ba.manifest_hash(advice)==proof, 'KI-Bericht während der Prüfung geändert')
    counts = Counter(row['status'] for row in rows.values())
    examples = []
    for row in rows.values():
        if row['status']=='suggestion' and len(examples)<10:
            examples.append(dict(artist=str(row['artist'])[:240],album=str(row['album'])[:240],
                                 release=int(row['release']),confidence=float(row['confidence'])))
    return dict(assessed=counts['suggestion']+counts['uncertain'],suggestions=counts['suggestion'],
                held=counts['held'],examples=examples)


def publish(db, selection, proof, report, selection_stats, advice=None, advice_proof=None):
    """Report only after joining actual persisted receipts, never count a preview."""
    now = int(time.time())
    total, repaired, releases = 0, 0, 0
    examples = []
    with report.open() as f:
        for line in f:
            entry = json.loads(line).get('group', {})
            if entry.get('status')=='edition_review' and len(examples)<12:
                examples.append({k:entry[k] for k in ('artist','album','tracks')})
    for doc in read_rows(selection,proof):
        for aid, items in groups(doc).items():
            key = ba.digest(['orphan40',proof,doc['folder'],aid])
            job = db.job(key)
            if job and job.get('verified40') and job['status']=='verified' and job.get('manifest40')==proof:
                expected = {i['target']['track'] for i in items}
                evidence = job['evidence']
                need(len(items)==len(evidence)==len(expected) and expected=={i['track'] for i in evidence}
                     and all(i.get('target40') and i.get('pcm') and i.get('source40') for i in evidence)
                     and set(job['receipt'])=={str(n) for n in expected}, 'Unvollständige Zielbestätigung')
                total += len(items)
                releases += 1
                repaired += sum(any(not k.startswith('musicbrainz_') for k in i['changes']) for i in evidence)
    need(selection_stats['proof']==proof and ba.manifest_hash(report)==selection_stats['report_sha256'],
         'Prüfbericht stimmt nicht mit der Auswahl überein')
    counters = {k:int(selection_stats['counts'].get(k,0)) for k in
                ('folders','tracks','candidates','samples','conflicts','sample_failed')}
    public = dict(**counters,at=now,verified=total,releases=releases,repairs=repaired,examples=examples,
                  editions=selection_stats['albums'].get('edition_review',0))
    if any(k.startswith('identity_') for k in selection_stats['counts']):
        public['recognition'] = {k:int(selection_stats['counts'].get('identity_' + k,0))
                                 for k in ('ok','unknown','error')}
    if advice is not None or advice_proof is not None:
        need(advice is not None and advice_proof, 'KI-Bericht und Prüfsumme gemeinsam angeben')
        public['ai'] = review_summary(advice, advice_proof, selection_stats.get('scan'))
    db.put('report43',public)
    return public


def main():
    import music22
    from operations22 import Operations
    from runtime22 import context
    parser = argparse.ArgumentParser(description='Books & Audio · erweiterter NVMe-Bestandslauf')
    parser.add_argument('action',choices=['select','report'])
    parser.add_argument('--manifest',type=Path,required=True,help='Scan für select, Auswahl für report')
    parser.add_argument('--proof',required=True)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--summary',type=Path,required=True)
    for k in ('root','guard','out','cache','catalog'):
        parser.add_argument('--'+k,type=Path)
    parser.add_argument('--advice',type=Path)
    parser.add_argument('--advice-proof')
    args = parser.parse_args()
    os.umask(0o077)
    ctx = context(Operations())
    if args.action=='report':
        with music22.database(ctx) as db:
            value = publish(db,args.manifest,args.proof,args.report,json.loads(args.summary.read_text()),
                            args.advice,args.advice_proof)
        print(json.dumps({k:v for k,v in value.items() if k!='examples'}))
        return
    if not all([args.root,args.out,args.guard,args.catalog,args.cache]):
        parser.error('Für select fehlen --root, --guard, --out, --cache oder --catalog')
    need(not args.summary.resolve().is_relative_to(ba.path_root(args.root)), 'Privaten Berichtspfad wählen')
    with music22.database(ctx,False) as db:
        from music_routes52 import consent
        from music_pipeline46 import active
        cfg, options = db.config, policy(db)
        recognition = (ctx, consent(db)) if (active(db) or {}).get('ai') else None
    result = plan(args, cfg, options, recognition=recognition)
    result['report_sha256'] = ba.manifest_hash(args.report)
    with args.summary.open('x') as out:
        json.dump(result,out)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
