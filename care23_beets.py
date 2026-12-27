"""Local Beets review and album grouping over Books & Audio's verified NVMe copies."""
from collections import Counter
import re
import shlex
from types import SimpleNamespace
from third_party.care.beets.mapping import __group as group_key

from ai22 import _clean
from music_audio import Review, digest, norm
from third_party.care.beets.cursor import Cursor
from third_party.care.beets.progress import FolderStatus, Progress


def _text(value):
    return _clean(str(value or ''))[:240]


def _progress(row):
    if row.get('status') == 'sent':
        return FolderStatus.IMPORTING, Progress.IMPORTING
    if row.get('status') == 'inspected':
        return FolderStatus.PREVIEWED, Progress.PREVIEW_COMPLETED
    if row.get('status') == 'ready':
        return FolderStatus.PENDING, Progress.READING_FILES
    return FolderStatus.NOT_STARTED, Progress.NOT_STARTED


def source(db, key):
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}',key):
        raise Review('Ungültige Kopie')
    row = db.get('audio-entry:'+key)
    if not row or row.get('id')!=key:
        raise Review('Arbeitskopie nicht mehr verfügbar')
    return row


def rows(db):
    result = []
    for (key,) in db.db.execute("SELECT k FROM meta WHERE k LIKE 'audio-entry:%' LIMIT 250"):
        row = db.get(key)
        proof = row.get('proof',{})
        tags = proof.get('tags',{})
        phase, progress = _progress(row)
        artist, album = group_key(SimpleNamespace(albumartist=tags.get('albumartist'), artist=tags.get('artist'),
                                                  album=tags.get('album')))
        edition = tags.get('musicbrainz_albumid')
        group = digest([norm(artist),norm(album),edition]) if album and artist else None
        result.append(dict(id=row['id'], name=_text(row['name']), title=_text(tags.get('title')),
                           artist=_text(artist), album=_text(album), group=group, size=row['size'],
                           runtime=round(proof.get('samples',0)/(proof.get('rate') or 1),2),
                           created=row['created'], source=row.get('source','upload'),
                           genre=_text(tags.get('genre')), disc=_text(tags.get('discnumber')),
                           track=_text(tags.get('tracknumber')),
                           identifiers=row.get('beets',{}).get('refs',{}) | {k:tags.get(k) for k in ('musicbrainz_albumid','musicbrainz_trackid',
                                'musicbrainz_releasetrackid') if isinstance(tags.get(k),str) and
                                re.fullmatch(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}',tags[k],re.I)},
                           status=row['status'], phase=phase.name, progress=progress.value,
                           audio=(proof.get('pcm'),proof.get('rate'),proof.get('channels'),proof.get('bits'))
                           if proof.get('pcm') else None, parent=row.get('parent'), derived=row.get('derived'),
                           version=_text(row.get('beets',{}).get('version')),
                           editable=(phase==FolderStatus.PREVIEWED and not row.get('parent')
                                     and not row.get('derived') and (row.get('source')!='library' or bool(row.get('batch'))))))
    counts = Counter(r['audio'] for r in result if r['audio'] and not r['parent'])
    for row in result:
        recording = row.pop('audio')
        row['duplicates'] = counts[recording]-1 if recording and not row['parent'] else 0
    return sorted(result,key=lambda r:(r['created'],r['id']),reverse=True)


def browse(db,p):
    query,mode = p.get('query',''),p.get('mode','all')
    sort,desc = p.get('sort','created'),p.get('desc',True)
    fields = ('title','name','artist','album','genre','source','status')
    if sort not in (*fields,'runtime','size','created','track') or type(desc) is not bool:
        raise Review('Sortierung prüfen')
    if not isinstance(query,str) or len(query)>120 or mode not in ('all','duplicate','ready','corrected','upload'):
        raise Review('Suchtext oder Filter überprüfen')
    records = rows(db)
    try:
        parts=shlex.split(query)
    except ValueError:
        parts=[query]
    def matches(r, term):
        key, sep, word=term.partition(':')
        return (norm(word) in norm(r[norm(key)]) if sep and norm(key) in fields else
                any(norm(term) in norm(r[k]) for k in fields))
    selected = [r for r in records if all(matches(r,t) for t in parts)
                and (mode=='all' or mode=='duplicate' and r['duplicates'] or mode=='ready' and r['editable']
                     or mode=='corrected' and r['parent'] or mode=='upload' and r['status']=='upload')]
    def order(row):
        if sort=='track':
            return (norm(row['artist']),norm(row['album']),*(s.split('/')[0].zfill(8) for s in (row['disc'],row['track'])))
        return norm(row[sort]) if sort in fields else row[sort]
    selected.sort(key=order,reverse=desc)
    key = digest([mode,query,sort,desc,[(r['id'],r['status'],r['derived']) for r in selected]])
    offset = 0
    if p.get('cursor'):
        try:
            if not isinstance(p['cursor'],str) or len(p['cursor'])>600:
                raise ValueError()
            c = Cursor.from_string(p['cursor'])
            if (c.order_by_column,c.order_by_direction,c.last_order_by_value)!=('created','desc',key):
                raise ValueError()
            offset = 1+next(i for i,row in enumerate(selected) if row['id']==c.last_id)
        except (ValueError,TypeError,StopIteration,KeyError,AttributeError,RecursionError):
            raise Review('Liste geändert. Suche neu starten.') from None
    page = selected[offset:offset+25]
    cursor = None
    if offset + len(page) < len(selected):
        cursor = Cursor('created','desc',key,page[-1]['id']).to_string()
    groups = Counter(r['group'] for r in records if r['group'] and r['editable'])
    for item in page:
        item['related'] = groups.get(item['group'],0)
    return dict(rows=page,cursor=cursor,total=len(selected),
                stats=dict(items=len(records),artists=len({r['artist'] for r in records if r['artist']}),
                           albums=len(groups),size=sum(r['size'] for r in records),
                           labels=len({r['identifiers']['label'].casefold() for r in records if r['identifiers'].get('label')}),
                           runtime=round(sum(r['runtime'] for r in records if not r['parent'])),
                           duplicates=sum(bool(r['duplicates']) for r in records)))


def handle(db,ctx,action,p):
    import music22
    if action=='library':
        return browse(db,p)
    if action=='catalogue':
        grouped = {}
        for item in rows(db):
            artist = item['artist'] or 'Ohne Interpret'
            group = grouped.setdefault(artist, {})
            album = item['album'] or 'Ohne Album'
            group.setdefault(album, []).append({k:item[k] for k in
                ('id','title','name','created','runtime','status','track','disc','identifiers')})
        return dict(artists=grouped)
    if action in ('preview','cover','peaks'):
        import care23_media
        return care23_media.render(db,p,action)
    if action=='detail':
        item = source(db,p.get('id'))
        proof = item.get('proof',{})
        return dict(tags={k:_text(v) for k,v in proof.get('tags',{}).items() if v},
                    description=_text(item.get('beets',{}).get('description')),
                    format={k:proof[k] for k in ('rate','samples','bits','channels','bitrate') if k in proof})
    if action=='session':
        group = p.get('group')
        if not isinstance(group,str) or not group:
            raise Review('Albumgruppe fehlt')
        return dict(rows=[r for r in rows(db) if r['group']==group and r['editable']])
    if action=='jobs':
        jobs = db.get('batch',[])
        return dict(total=len(jobs),rows=[dict(name=_text(str(t['file']['path']).split('/')[-1]),
                     source=t.get('channel'),state=t.get('state'),reason=_text(t.get('reason')))
                     for t in jobs[:250]],last=db.get('last'),pending=db.pending())
    if not db.config['enabled']:
        raise Review('Musikprofil aktivieren')
    if action in ('archive_offer','archive'):
        import beets_archives25
        return beets_archives25.inspect(db,ctx,p,action=='archive')
    if action in ('stage_offer','stage'):
        import care23_transfer
        return care23_transfer.stage(db,ctx,p,action=='stage')
    if action in ('compare','plan','apply','find'):
        import care23_candidates
        return care23_candidates.handle(db,ctx,action,p)
    if action=='revert':
        import music_batch
        music22.require_window(ctx)
        if p.get('confirm') is not True:
            raise Review('Rücknahme bestätigen')
        item = source(db,p.get('id'))
        if (not item.get('parent') or db.pending() or any(item['id'] in str(t) for t in db.get('batch',[]))):
            raise Review('Korrektur oder offene Aufträge prüfen')
        music_batch.revert(db,music22.Lidarr(db.config,ctx),ctx,item)
        return dict(restored=True)
    raise Review('Unbekannte Aktion')
