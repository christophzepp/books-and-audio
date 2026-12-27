"""Album ReplayGain for verified NVMe copies. All source files remain read-only."""
from collections import defaultdict
import codec25
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import subprocess

from music22 import require_window
from music_audio import Review, digest, mounted, sha256_file
from music_discovery import MBID
from music_lidarr import positive

DEMUX = {'.flac':'flac','.mp3':'mp3','.opus':'ogg','.ogg':'ogg','.m4a':'mov'}
TAGS = ('REPLAYGAIN_ALBUM_GAIN','REPLAYGAIN_ALBUM_PEAK')


def edition(record,files,tracks,rows):
    """Fail closed on ambiguous editions or incomplete track/medium information."""
    if not 1<=len(rows)<=100 or len(rows)!=len(tracks) or len(rows)!=len(files):
        return
    try:
        stats=record['statistics']
        releases=[r for r in record['releases'] if r.get('monitored') is True]
        if len(releases)!=1:
            return
        release=releases[0]
        if any(positive(value)!=len(rows) for value in (stats['totalTrackCount'],stats['trackFileCount'],
                                                         release['trackCount'])):
            return
        album_id=release['foreignReleaseId'].lower()
        if not MBID.fullmatch(album_id):
            return
        discs=defaultdict(set)
        ids=set()
        proofs={}
        for track,row in zip(tracks,rows,strict=True):
            if track.get('albumReleaseId') and track['albumReleaseId']!=positive(release['id']):
                return
            disc=positive(track['mediumNumber'])
            pos=str(track['trackNumber'])
            if not re.fullmatch('[0-9]{1,3}',pos) or int(pos)<=0 or int(pos) in discs[disc]:
                return
            discs[disc].add(int(pos))
            part=track['foreignTrackId'].lower()
            recording=track['foreignRecordingId'].lower()
            if part in ids or not MBID.fullmatch(part) or not MBID.fullmatch(recording):
                return
            ids.add(part)
            proofs[row['id']]=dict(album=album_id,track=part,recording=recording,disc=disc,pos=int(pos))
        if (len(proofs)!=len(rows) or set(discs)!=set(range(1,len(discs)+1))
                or any(v!=set(range(1,len(v)+1)) for v in discs.values())):
            return
        return proofs
    except (ValueError,TypeError,KeyError,AttributeError):
        return


def validate(proof,expected):
    tags=proof['tags']
    for label,key in (('musicbrainz_albumid','album'),('musicbrainz_releasetrackid','track'),
                      ('musicbrainz_trackid','recording')):
        if tags.get(label,'').lower()!=expected[key]:
            raise Review('MusicBrainz-Ausgabe oder Aufnahme für Album-Gain nicht bestätigt')
    for label,key in (('discnumber','disc'),('tracknumber','pos')):
        if tags.get(label) and tags[label].split('/')[0].lstrip('0')!=str(expected[key]):
            raise Review('Reihenfolge der Albumdateien weicht ab')
    if proof['channels'] not in (1,2):
        raise Review('Album-Gain unterstützt Mono und Stereo')


def fingerprint(info,tracks):
    return digest([info['edition'],[t['id'] for t in tracks]])


def batch(info,tracks,p,jobs):
    edition=info.get('edition')
    if not edition or len(jobs)!=len(edition) or set(p['ids'])!=set(edition):
        raise Review('Für Album-Gain alle eindeutig zugeordneten Titel derselben Ausgabe wählen')
    loudness=p.get('loudness',-18)
    peak=p.get('true_peak',True)
    if type(loudness) is not int or not -30<=loudness<=-5 or type(peak) is not bool:
        raise Review('Lautheit zwischen −30 und −5 LUFS und Spitzenmessung prüfen')
    # Tubifarry Notifications/ReplayGain/ReplayGainSettings.cs, without header rewriting.
    clip=p.get('clip','positive')
    opus=p.get('opus_mode','standard')
    engine=p.get('gain_engine','ffmpeg')
    if engine not in ('ffmpeg','rsgain'):raise Review('Messprogramm prüfen')
    if opus in ('header_track','header_album'):engine='rsgain'
    timeout=p.get('timeout',240)
    skip=p.get('skip_existing',False)
    if (clip not in ('positive','always','off') or opus not in ('standard','r128','r128_23','header_track','header_album')
            or type(timeout) is not int or not 10<=timeout<=1800 or type(skip) is not bool):
        raise Review('Spitzenschutz, Opus-Tags oder Zeitlimit für Album-Gain prüfen')
    order=sorted(edition,key=lambda key:(edition[key]['disc'],edition[key]['pos']))
    return dict(jobs[0],title=info['title'],batch=True,outputs=[],order=order,
                loudness=loudness,peak=peak,clip=clip,gain_engine=engine,opus_mode=opus,timeout=timeout,skip_existing=skip,
                albumproof=fingerprint(info,tracks))


def work_dir(stage,job):
    location=mounted(stage)/('.album-'+job['key'])
    if not job['outputs']:
        location.mkdir(mode=0o700)
    st=location.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode & 0o077:
        raise Review('Arbeitsordner für Album-Gain prüfen')
    if job.get('inode') and [st.st_dev,st.st_ino]!=job['inode']:
        raise Review('Album-Arbeitsordner wurde ersetzt')
    job['inode']=[st.st_dev,st.st_ino]
    return location


def measure(paths,peak,timeout=240):
    """R128 loudness of a single concatenated stream, no averaging of per-track values."""
    cmd=[codec25.program('ffmpeg'),'-nostdin','-hide_banner','-nostats','-loglevel','info','-xerror','-filter_complex_threads','1']
    filters=[]
    for i,path in enumerate(paths):
        cmd+=['-threads','1','-protocol_whitelist','file','-f',DEMUX[path.suffix],'-i',str(path)]
        filters.append(f'[{i}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[t{i}]')
    streams=''.join(f'[t{i}]' for i in range(len(paths)))
    mode='true' if peak else 'sample'
    filters.append(f'{streams}concat=n={len(paths)}:v=0:a=1,ebur128=peak={mode}:framelog=verbose[out]')
    cmd+=['-filter_complex',';'.join(filters),'-map','[out]','-threads','1',
          '-c:a','pcm_f32le','-f','hash','-hash','sha256','-']
    try:
        run=subprocess.run(cmd,check=True,timeout=timeout,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    except (OSError,subprocess.SubprocessError):
        raise Review('Album-Gain konnte nicht gemessen werden') from None
    text=run.stderr.decode(errors='replace').rsplit('Summary:',1)[-1]
    result=run.stdout.decode().strip()
    loud=re.search(r'I:\s*([+-]?\d+\.?\d*) LUFS',text)
    top=re.search(r'Peak:\s*([+-]?\d+\.?\d*) dBFS',text)
    if not loud or not top or not re.fullmatch('SHA256=[a-f0-9]{64}',result):
        raise Review('Unvollständige Lautheits- oder Spitzenmessung')
    actual,maximum=float(loud[1]),float(top[1])
    if not -70<actual<10 or not -120<maximum<24:
        raise Review('Stille oder ungültiger Messbereich')
    return actual,maximum,result


def write_tags(path,expected,values,keys=TAGS):
    import mutagen
    fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW)
    with os.fdopen(fd,'r+b') as handle:
        st=os.fstat(handle.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=os.geteuid()
                or hashlib.file_digest(handle,'sha256').hexdigest()!=expected):
            raise Review('Albumkopie vor dem Schreiben verändert')
        handle.seek(0)
        file=mutagen.File(handle)
        if file.tags is None:
            file.add_tags()
        if path.suffix=='.opus':
            for key in (*TAGS,'R128_ALBUM_GAIN'):
                if key in file:
                    del file[key]
        for key,value in zip(keys,values,strict=True):
            if path.suffix=='.mp3':
                from mutagen.id3 import TXXX
                file.tags.add(TXXX(encoding=3,desc=key,text=[value]))
            elif path.suffix=='.m4a':
                file['----:com.apple.iTunes:'+key]=[value.encode()]
            else:
                file[key]=[value]
        handle.seek(0)
        file.save(handle)
        handle.flush()
        os.fsync(handle.fileno())
        handle.seek(0)
        check=mutagen.File(handle)
        for key,want in zip(keys,values,strict=True):
            if path.suffix=='.mp3':
                value=check.tags['TXXX:'+key].text[0]
            elif path.suffix=='.m4a':
                value=check['----:com.apple.iTunes:'+key][0].decode()
            else:
                value=check[key][0]
            if value!=want:
                raise Review('Album-Tags konnten nicht bestätigt werden')


def adjust(value,maximum,clip):
    # Reserve 0.1 dB for the precision of FFmpeg's reported peak.
    if clip=='always':
        return min(value,-maximum-.1)
    if clip=='positive' and value>0:
        return max(0.0,min(value,-maximum-.1))
    return value


def existing(paths,r128):
    import mutagen
    current=None
    for path in paths:
        tags=mutagen.File(path).tags
        values={}
        for key in tags.keys() if tags is not None else ():
            label=key.rsplit(':',1)[-1].upper()
            if label not in (*TAGS,'R128_ALBUM_GAIN'):
                continue
            value=tags[key][0]
            values[label]=value.decode() if isinstance(value,bytes) else str(value)
        if r128:
            if not re.fullmatch(r'[+-]?\d{1,5}',values.get('R128_ALBUM_GAIN','')):
                return False
            if not -32768<=int(values['R128_ALBUM_GAIN'])<=32767:
                return False
        elif (not re.fullmatch(r'[+-]?\d+(\.\d+)? dB',values.get(TAGS[0],'')) or
                not re.fullmatch(r'\d+(\.\d+)?',values.get(TAGS[1],''))):
            return False
        if current is not None and current!=values:
            return False
        current=values
    return bool(current)


def finish(stage,location,job,ctx):
    paths=[]
    for i,item in enumerate(job['outputs']):
        directory=mounted(location/('export-'+str(i+1).zfill(3)))
        path=directory/Path(item['path']).name
        if path.suffix not in DEMUX:
            raise Review('Album-Gain unterstützt FLAC, MP3, Opus, Vorbis und M4A')
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_uid!=os.geteuid() or sha256_file(path)!=item['sha256']:
            raise Review('Geprüfte Albumkopie hat sich geändert')
        paths.append(path)
    require_window(ctx)
    opus=job.get('opus_mode','standard')
    if opus!='standard' and not all(path.suffix=='.opus' for path in paths):
        raise Review('R128-Modus erfordert reine Opus-Ausgabe')
    timeout=job.get('timeout',240)
    header_mode=opus in ('header_track','header_album')
    if job.get('skip_existing') and (all(codec25.header(p) for p in paths) if header_mode else existing(paths,opus!='standard')):
        extra=['Einheitliche Album-Tags übernommen']
    elif job.get('gain_engine')=='rsgain':
        if not header_mode:before=measure(paths,job['peak'],timeout)[2]
        extra=codec25.apply(paths,job,timeout,lambda:require_window(ctx))
        if not header_mode and measure(paths,job['peak'],timeout)[2]!=before:
            raise Review('Audiosignal nach rsgain verändert')
    else:
        actual,maximum,audio=measure(paths,job['peak'],timeout)
        level=-23 if opus=='r128_23' else job['loudness']
        adjustment=adjust(level-actual,maximum,job.get('clip','positive'))
        gain=f'{adjustment:+.2f} dB'
        peak=f'{math.pow(10,maximum/20):.8f}'
        values,keys=([gain,peak],TAGS) if opus=='standard' else ([str(round(adjustment*256))],('R128_ALBUM_GAIN',))
        for path,result in zip(paths,job['outputs'],strict=True):
            require_window(ctx)
            write_tags(path,result['sha256'],values,keys)
        if measure(paths,job['peak'],timeout)!=(actual,maximum,audio):
            raise Review('Audiosignal nach Album-Gain nicht identisch')
        extra=[f'{actual:.1f} LUFS',f'Album-Gain {gain}',f'Peak {peak}']
    final=stage/('album-'+job['key'])
    if final.exists() or final.is_symlink():
        raise Review('Ziel des Albumexports ist belegt')
    require_window(ctx)
    hashes={str(path.relative_to(location)):sha256_file(path) for path in paths}
    size=sum(path.stat().st_size for path in paths)
    location.rename(final)
    return dict(name=final.name,extra=[f'{len(paths)} Titel',*extra],
                sha256=digest(hashes),files=hashes,size=size)
