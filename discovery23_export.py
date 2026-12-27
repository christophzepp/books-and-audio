"""Independent, explicit transcodes from a verified Lidarr library into the NVMe stage."""
from pathlib import Path
import os
import re
import secrets
import shutil
import subprocess
import threading
import time

import music22
import codec25
import discovery23_gain as gain_album
import discovery24_audio as audio
from music22 import require_window
from music_audio import Review, copy_checked, digest, mounted, norm, opened, relative, sha256_file, stamp, verify_copy
from music_care import safe
from music_discovery import native_album, text
from music_lidarr import positive
from discovery23_tubifarry import parse, rules, test_rules, LOSSLESS

ENCODERS = {
    'mp3':('libmp3lame','mp3','mp3'),
    'aac':('aac','m4a','mov'),
    'mp4':('aac','m4a','mov'),
    'opus':('libopus','opus','ogg'),
    'vorbis':('libvorbis','ogg','ogg'),
    'ogg':('libvorbis','ogg','ogg'),
    'wma':('wmav2','wma','asf'),
    'flac':('flac','flac','flac'),
    'wav':('pcm_s16le','wav','wav'),
    'aiff':('pcm_s16be','aiff','aiff'),
    'alac':('alac','m4a','mov'),
}
DEFAULT = dict(rules=[dict(key='flac:24:>48000',value='flac:16:44100'),dict(key='flac',value='opus:160')],
               artists=[], lyrics=False, gain=False, cover=False,inputs=audio.DEFAULT)
PENDING = 'audioExportPending23'
HISTORY = 'audioExportHistory23'


def state(db):
    scope=digest(db.config)
    current=db.get('audioExport23',{})
    valid=current.get('scope')==scope
    pending=db.get(PENDING,[])
    history=[x for x in db.get(HISTORY,[]) if x['scope']==scope][:25]
    return dict(config=DEFAULT|current['config'] if valid else DEFAULT,revision=digest([scope,current]),
                pending=[dict(title=x['title'],state=x['state'],progress=len(x.get('outputs',[])),total=len(x.get('order',[]))) for x in pending if x['scope']==scope],
                history=[{k:v for k,v in x.items() if k!='scope'} for x in history],
                busy=bool(pending),changed=bool(not valid and current))


def save(db,p):
    cfg=p.get('config')
    if isinstance(cfg,dict) and 'inputs' not in cfg:
        cfg=dict(cfg,inputs=audio.DEFAULT)
    if not isinstance(cfg,dict) or set(cfg)!=set(DEFAULT) or p.get('revision')!=state(db)['revision'] or db.get(PENDING):
        raise Review('Einstellungen neu laden oder laufenden Export abwarten')
    groups=cfg['inputs']
    if (not isinstance(groups,list) or not 1<=len(groups)<=len(audio.GROUPS)
            or not all(k in audio.GROUPS for k in groups) or len(set(groups))!=len(groups)):
        raise Review('Mindestens ein gültiges Eingangsformat wählen')
    if (any(type(cfg[k]) is not bool for k in ('gain','lyrics','cover')) or
            not isinstance(cfg['artists'],list) or len(cfg['artists'])>100):
        raise Review('Exportoptionen prüfen')
    for rule in rules(cfg['rules']):
        if rule['output'] not in ENCODERS:
            raise Review('Ausgabeformat für den Export nicht unterstützt')
    names=set()
    for entry in cfg['artists']:
        if not isinstance(entry,dict) or set(entry)!={'key','value'}:
            raise Review('Künstler und Tag angeben')
        artist=norm(text(entry['key']))
        if artist in names:
            raise Review('Doppelter Künstlername')
        tag=text(entry['value'],80).lower()
        if tag!='no-conversion':
            match=re.fullmatch(r'([a-z]+)(?:-(\d+)k?)?',tag)
            if not match or match[1] not in ENCODERS:
                raise Review('Künstler-Tag als opus-160, flac oder no-conversion angeben')
            parse('flac',match[1]+(':'+match[2] if match[2] else ''))
        names.add(artist)
    db.put('audioExport23',dict(scope=digest(db.config),config=cfg))
    return state(db)


def album(api,ctx,cfg,ident,inputs=audio.DEFAULT):
    require_window(ctx)
    record=api.get('album/'+str(positive(ident)))
    if record.get('id')!=ident:
        raise Review('Albumkennung nicht eindeutig')
    artist=api.get('artist/'+str(positive(record['artistId'])))
    if set(record.get('tags') or []) & set(cfg['protected_tags']):
        raise Review('Geschütztes Album')
    item=native_album(dict(record,artist=artist),cfg)
    if not item['monitored']:
        raise Review('Künstler und Album müssen überwacht sein')
    files = api.get('trackfile',albumId=ident)
    tracks = api.get('track',albumId=ident)
    if len(files)>250 or len(tracks)>250:
        raise Review('Album mit mehr als 250 Dateien oder Titeln')
    rows=[]
    for track in tracks:
        if (track.get('albumId')!=ident or track.get('artistId',artist['id'])!=artist['id']
                or not track.get('trackFileId') or track.get('hasFile') is not True):
            continue
        hits=[f for f in files if f.get('id')==track['trackFileId'] and f.get('albumId',ident)==ident]
        if len(hits)!=1 or len([t for t in tracks if t.get('trackFileId')==track['trackFileId']])!=1:
            continue
        entry=hits[0]
        if entry.get('artistId',artist['id'])!=artist['id'] or set(entry.get('tags') or []) & set(cfg['protected_tags']):
            continue
        path=entry['path']
        relative(path,artist['path'])
        rel=relative(path,cfg['library'])
        ext=rel.suffix[1:].lower()
        if not audio.accepts(ext,inputs,cfg['formats']):
            continue
        size=positive(entry['size'])
        duration=positive(track['duration'])
        if size>min(2048,cfg['max_mb'])*1048576 or duration>4*3600*1000:
            continue
        version=digest([digest(cfg),item,artist['id'],track['id'],entry['id'],str(rel),size,duration,
                        entry.get('dateAdded'),track.get('foreignTrackId'),track['title']])
        rows.append(dict(id=version,album=ident,title=safe(track['title']),artist=safe(item['artist']),
                         path=str(rel),format=ext,size=size,duration=duration))
    item['edition']=gain_album.edition(record,files,tracks,rows)
    return item,rows


def preview(db,api,ctx,p,accept):
    if db.pending() or db.get(PENDING):
        raise Review('Erst die offenen Aufträge prüfen')
    current=state(db)
    if p.get('revision')!=current['revision'] or current['changed']:
        raise Review('Zuordnung geändert. Regeln erneut speichern')
    ident=positive(p['album'])
    info,tracks=album(api,ctx,db.config,ident,current['config']['inputs'])
    key=digest([tracks,current['revision'],info['edition']])
    if not accept:
        db.put('audioExportPreview23',dict(key=key,stamp=time.time()))
        return dict(key=key,title=info['title'],artist=info['artist'],complete=bool(info['edition']),
                    tracks=[{k:v for k,v in t.items() if k!='path'} for t in tracks])
    prev=db.get('audioExportPreview23') or {}
    ids=p.get('ids')
    if (p.get('confirm') is not True or prev.get('key')!=key or p.get('key')!=key or
            not 0<=time.time()-prev['stamp']<=300 or not isinstance(ids,list) or not 1<=len(ids)<=100):
        raise Review('Erneut prüfen und bis zu 100 Titel bestätigen')
    chosen=[t for t in tracks if t['id'] in ids]
    if len(chosen)!=len(ids):
        raise Review('Titel fehlen oder wurden doppelt ausgewählt')
    if sum(t['size'] for t in chosen)>db.config['max_mb']*1048576:
        raise Review('Gesamte Auswahl über dem Eingangsgrößenlimit')
    jobs=[dict(id=t['id'],album=ident,title=t['title'],scope=digest(db.config),state='Vorgemerkt',
               key=secrets.token_hex(16),revision=current['revision']) for t in chosen]
    if p.get('album_gain') is True:
        jobs=[gain_album.batch(info,tracks,p,jobs)]
    db.put('audioExportPreview23',None)
    db.put(PENDING,jobs)
    return state(db)


def encode_args(rule,proof):
    output=rule['output']
    encoder,ext,demux=ENCODERS[output]
    quality=rule['quality']
    options=[]
    if output in LOSSLESS:
        bits=quality or proof['bits']
        sample=rule['sample'] or proof['rate']
        if bits>proof['bits'] or sample>proof['rate'] or (bits==32 and output in ('flac','alac')):
            raise Review('Bittiefe oder Abtastrate würde erhöht oder nicht unterstützt')
        if output in ('wav','aiff'):
            encoder='pcm_s'+str(bits)+('le' if output=='wav' else 'be')
        else:
            options+=['-sample_fmt','s16' if bits==16 else 's32','-bits_per_raw_sample',str(bits)]
        options+=['-ar',str(sample)]
    else:
        if rule['cbr'] and output not in ('mp3','opus'):
            raise Review('CBR nur für MP3 und Opus')
        if output=='opus' and rule['cbr']:
            options+=['-vbr','off']
        options+=['-b:a',str(quality or (192 if output=='mp3' else 128))+'k']
    return ['-c:a',encoder]+options,ext,demux


def run(cmd,collect=False):
    try:
        return subprocess.run([codec25.program('ffmpeg'),'-nostdin','-hide_banner','-nostats','-loglevel',
                     'info' if collect else 'error','-xerror','-n','-threads','1',
                     '-protocol_whitelist','file']+cmd, stdout=subprocess.DEVNULL,
                     stderr=subprocess.PIPE if collect else subprocess.DEVNULL,
                     check=True,timeout=240).stderr
    except (OSError,subprocess.SubprocessError):
        raise Review('Konvertierung fehlgeschlagen. Format, Codec und Zeitlimit prüfen') from None


def verify(path, demux, proof):
    # Decode the entire output to the same PCM layout without buffering the stream.
    cmd=[codec25.program('ffmpeg'),'-nostdin','-v','error','-xerror','-threads','1','-protocol_whitelist','file',
         '-f',demux,'-i',str(path),'-map','0:a:0','-ar',str(proof['rate']),'-f','s16le','-']
    total=0
    with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        timer=threading.Timer(240,proc.kill)
        timer.start()
        try:
            while chunk:=proc.stdout.read(262144):
                total+=len(chunk)
                if total>2*proof['channels']*(proof['samples']+proof['rate']):
                    proc.kill()
                    break
            if proc.wait() or not total or abs(total-2*proof['channels']*proof['samples'])>2*proof['channels']*proof['rate']*.3:
                raise Review('Ausgabe nicht vollständig dekodierbar oder Laufzeit abweichend')
        finally:
            timer.cancel()


def extras(source,target,cfg):
    import mutagen
    if not any(cfg[k] for k in ('gain','lyrics','cover')):
        return []
    if not cfg['lyrics'] and not cfg['cover']:
        return []
    item=mutagen.File(source) if source.suffix in ('.flac','.mp3') else None
    if source.suffix[1:] in audio.INPUTS:
        words,art=audio.sidecars(source)
    elif source.suffix=='.flac':
        words=(item.get('lyrics') or [''])[0]
        art=next((x for x in item.pictures if x.type==3),None)
    else:
        words=next((x.text for x in item.tags.getall('USLT')), '') if item.tags else ''
        art=next((x for x in item.tags.getall('APIC') if x.type==3),None) if item.tags else None
    outputs=[]
    if cfg['lyrics'] and words and len(words.encode())<=262144:
        suffix='.lrc' if re.search(r'\[\d+:\d\d[.:]\d+\]',words) else '.txt'
        with target.with_suffix(suffix).open('x',encoding='utf8') as f:
            f.write(words)
        outputs.append(suffix)
    if cfg['cover'] and art and len(art.data)<=5242880:
        suffix=('.png' if art.data.startswith(b'\x89PNG\r\n\x1a\n') else '.jpg'
                if art.data.startswith(b'\xff\xd8\xff') and art.data.endswith(b'\xff\xd9') else None)
        if suffix:
            with target.with_suffix(suffix).open('xb') as f:
                f.write(art.data)
            outputs.append(suffix)
    return outputs


def render(db,ctx,record,job,stage_dir=None,edition=None):
    import mutagen
    cfg=state(db)['config']
    stage=mounted(stage_dir or music22.STAGE)
    root=mounted(music22.LIBRARY)
    name='export-'+job['key']
    work=stage/name
    rel=Path(record['path'])
    require_window(ctx)
    with opened(root,rel) as fd:
        before=stamp(os.fstat(fd))
    if before[2]!=record['size']:
        raise Review('Größe seit der Auswahl geändert')
    budget=min(db.config['max_mb'],2048)*1048576
    if shutil.disk_usage(stage).free<before[2]+budget+128*1048576:
        raise Review('Zu wenig freier Speicher für eine unabhängige Kopie')
    work.mkdir(mode=0o700)
    source=work/('source.'+record['format'])
    try:
        sha=copy_checked(root,rel,source,before,budget)
        extended=record['format'] in audio.INPUTS
        proof=audio.probe(source,cfg['inputs']) if extended else verify_copy(source)
        codec=proof.get('codec',record['format'])
        if edition:
            gain_album.validate(proof,edition)
        if abs(1000*proof['samples']/proof['rate']-record['duration'])>db.config['tolerance_ms']:
            raise Review('Audiolänge stimmt nicht mit dem Katalog überein')
        if proof['tags']['title'] and norm(proof['tags']['title'])!=norm(record['title']):
            raise Review('Abweichender Dateititel')
        lossless=codec in LOSSLESS|{'ape'}
        value=proof['bits'] if lossless else proof['bitrate'] if extended else round(mutagen.File(source).info.bitrate/1000)
        tag=next((x['value'] for x in cfg['artists'] if norm(x['key'])==norm(record['artist'])),'')
        picked=test_rules(dict(rules=cfg['rules'],codec=codec,sample=proof['rate'],quality=value,tag=tag))
        if not picked.get('rule'):
            raise Review(picked['note'])
        rule=picked['rule']
        audio.guard(codec,value,rule)
        options,ext,demux=encode_args(rule,proof)
        target=work/('audio.'+ext)
        if edition and target.suffix not in gain_album.DEMUX:
            raise Review('Ausgabeformat unterstützt keine Album-Tags')
        origin=audio.source_args(source,proof.get('demux',record['format']))+['-map','0:a:0']
        gain=[]
        if cfg['gain']:
            msg=run(origin+['-af','replaygain','-f','null','-'],True).decode(errors='replace')
            for key in ('track_gain','track_peak'):
                m=re.search(key+r'\s*=\s*([+-]?\d+\.\d+(?: dB)?)',msg)
                if not m:
                    raise Review('ReplayGain konnte nicht bestimmt werden')
                gain+=['-metadata','REPLAYGAIN_'+key.upper()+'='+m.group(1)]
        run(origin+['-map_metadata','0','-threads','1']+options+gain+['-fs',str(budget),str(target)])
        if target.is_symlink() or target.stat().st_nlink!=1 or not 0<target.stat().st_size<budget:
            raise Review('Ungültige Ausgabedatei oder Größenlimit erreicht')
        verify(target,demux,proof)
        if lossless and rule['output'] in LOSSLESS:
            final=verify_copy(target) if ext=='flac' else audio.probe(target,audio.GROUPS)
            if (final['bits'], final['rate'])!=(rule['quality'] or proof['bits'],rule['sample'] or proof['rate']):
                raise Review('Gewünschte Bittiefe oder Abtastrate nicht erreicht')
            if final['rate']==proof['rate'] and final['bits']==proof['bits'] and final['pcm']!=proof['pcm']:
                raise Review('PCM-Vergleich der verlustfreien Kopie fehlgeschlagen')
        extra=extras(source,target,cfg)
        return dict(path=str(Path(db.config['stage'])/name/target.name),
                    extra=extra,size=target.stat().st_size,source=sha,sha256=sha256_file(target))
    finally:
        if not source.is_symlink() and source.is_file() and source.stat().st_nlink==1:
            source.unlink()


def tick(db,api,ctx):
    pending=db.get(PENDING,[])
    if not pending or db.pending() or not ctx['media_allowed']() or not db.config['enabled']:
        return False
    job=pending[0]
    entry=dict(key=job['key'],scope=job['scope'],title=job['title'],at=int(time.time()),
               folder=('.album-' if job.get('batch') else 'export-')+job['key'])
    if job['state']!='Vorgemerkt':
        entry.update(status='Unterbrochen. Arbeitsordner prüfen')
    else:
        job['state']='In Bearbeitung'
        db.put(PENDING,pending)
        try:
            if job['scope']!=digest(db.config) or job['revision']!=state(db)['revision']:
                raise Review('Konfiguration geändert. Bitte erneut freigeben')
            info,tracks=album(api,ctx,db.config,job['album'],state(db)['config']['inputs'])
            if job.get('batch'):
                if not info['edition'] or gain_album.fingerprint(info,tracks)!=job['albumproof']:
                    raise Review('Album wurde nach der Freigabe geändert')
                i=len(job['outputs'])
                stage=mounted(music22.STAGE)
                location=gain_album.work_dir(stage,job)
                if i<len(tracks):
                    ident=job['order'][i]
                    actual=next(t for t in tracks if t['id']==ident)
                    converted=render(db,ctx,actual,dict(key=str(i+1).zfill(3)),location,info['edition'][ident])
                    job['outputs'].append(converted)
                    job['state']='Vorgemerkt'
                    db.put(PENDING,pending)
                    return True
                result=gain_album.finish(stage,location,job,ctx)
                entry.update(result,status='Geprüft',path=str(Path(db.config['stage'])/result['name']))
            else:
                actual=next((r for r in tracks if r['id']==job['id']),None)
                if not actual:
                    raise Review('Zuordnung geändert oder geschützt')
                entry.update(render(db,ctx,actual,job),status='Geprüft')
        except Exception as exc:
            entry.update(status=str(exc) if isinstance(exc,Review) else 'Kopie oder Konvertierung prüfen')
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        db.put(HISTORY,([entry]+db.get(HISTORY,[]))[:100])
        db.put(PENDING,pending[1:])
    return True


def handle(db,api,ctx,action,p):
    if action=='state':
        return state(db)
    if action=='save':
        return save(db,p)
    if action=='cancel' and p.get('confirm') is True:
        pending=db.get(PENDING,[])
        if any(x['scope']!=digest(db.config) for x in pending):
            raise Review('Nur Aufträge des aktuellen Profils abbrechen')
        copies=[dict(key=x['key'],scope=x['scope'],title=x['title'],at=int(time.time()),
                     folder=('.album-' if x.get('batch') else 'export-')+x['key'],
                     status='Abgebrochen. Arbeitsordner prüfen')
                for x in pending if x.get('outputs') or x['state']=='In Bearbeitung']
        with db.db:
            db.db.execute('BEGIN IMMEDIATE')
            if copies:
                db.put(HISTORY,(copies+db.get(HISTORY,[]))[:100])
            db.put(PENDING,[])
        return state(db)
    if not db.config['enabled']:
        raise Review('Musikprofil aktivieren')
    require_window(ctx)
    if action=='find':
        term=norm(text(p['term']))
        results=[]
        for row in api.get('album',includeArtist='true'):
            if term not in norm(row.get('title')):
                continue
            try:
                item=native_album(row,db.config)
                if item['monitored']:
                    results.append(dict(id=item['localId'],artist=item['artist'],title=item['title']))
            except (TypeError,KeyError,ValueError):
                continue
            if len(results)>=25:
                break
        return dict(rows=results)
    if action in ('preview','apply'):
        return preview(db,api,ctx,p,action=='apply')
    raise Review('Unbekannter Audioauftrag')
