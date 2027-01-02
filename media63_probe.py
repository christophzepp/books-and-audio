"""Video proof via pinned regular files. No playlists, shell or network inputs."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile
import time

from music_audio import Review, opened, relative, stamp, tool

FORMATS = {'.mkv':'matroska','.mp4':'mov','.m4v':'mov','.ts':'mpegts','.avi':'avi','.webm':'matroska'}
BAD = re.compile(rb'invalid data found|error while decoding|error submitting packet|corrupt input packet|packet corrupt|moov atom not found|ebml header parsing failed|invalid nal unit size|invalid as first byte of an ebml', re.I)
CUT = re.compile(rb'file ended prematurely|partial file|truncating packet',re.I)


def gate(ctx):
    if not ctx.get('media_allowed',lambda:False)():
        raise Review('Medienfenster geschlossen')


def roots(opts):
    allow = os.getenv('BA_VIDEO_ROOTS63','/data/tv:/data/movies').split(':')
    return sorted([Path(p) for p in allow if p and p in (opts.get('roots') or allow)
                   and relative(p,'/')], key=lambda p:-len(p.parts))


def local(path,opts):
    relative(str(path),'/')
    if not any(r in path.parents for r in roots(opts)) or path.suffix.lower() not in FORMATS:
        raise Review('Video außerhalb der eingerichteten Ordner')
    return path


def locate(path,opts):
    relative(path,'/')
    maps = json.loads(os.getenv('BA_VIDEO_MAPPINGS63','{}'))
    for src in sorted(maps,key=len,reverse=True):
        if path.startswith(src+'/'):
            path = maps[src] + path[len(src):]
            relative(path,'/')
            break
    return local(Path(path),opts)


def writer(path,opts):
    maps = json.loads(os.getenv('BA_VIDEO_WRITES63','{}'))
    for root in roots(opts):
        if root in path.parents and str(root) in maps:
            return Path('/') / relative(maps[str(root)],'/') / path.relative_to(root)
    raise Review('Schreibpfad fehlt')


def read(path,directory=False):
    return opened(Path('/'),relative(str(path),'/'),directory)


def checksum(ctx,fd,out=None):
    os.lseek(fd,0,os.SEEK_SET)
    h = hashlib.sha256()
    n = 0
    while True:
        if n%32==0:
            gate(ctx)
        data = os.read(fd,2**20)
        if not data:
            return h.hexdigest()
        h.update(data)
        if out is not None:
            out.write(data)
        n += 1


def run(ctx,fd,suffix,op,output=None):
    gate(ctx)
    os.lseek(fd,0,os.SEEK_SET)
    args = [tool('ffprobe' if op=='probe' else 'ffmpeg'),'-hide_banner','-loglevel','warning',
            '-protocol_whitelist','file','-threads','2','-f',FORMATS[suffix]]
    if op != 'probe':
        args += ['-nostdin','-nostats','-xerror']
    if op == 'remux':
        args += ['-fflags','+genpts']
    args += ['-i','/dev/stdin']
    args += {
        'probe':['-show_format','-show_streams','-show_chapters','-of','json'],
        'decode':['-progress','pipe:1','-map','0:V','-map','0:a?','-threads','2',
                  '-abort_on','empty_output_stream','-f','null','-'],
        'remux':['-map','0','-c','copy','-map_metadata','0','-map_chapters','0',
                 '-f','mp4' if suffix=='.mp4' else 'matroska','-y','/dev/stdout'],
        'packets':['-map','0','-c','copy','-f','streamhash','-hash','sha256','pipe:1']
    }[op]
    deadline = time.monotonic()+(90 if op=='probe' else 7200)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with subprocess.Popen(args,stdin=fd,stdout=output or out,stderr=err) as proc:
            try:
                while proc.poll() is None:
                    gate(ctx)
                    if time.monotonic()>deadline or max(os.fstat(f.fileno()).st_size for f in (out,err))>8*2**20:
                        raise Review('Zeit- oder Protokollgrenze erreicht')
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        out.seek(0)
        err.seek(0)
        data, log = out.read(8*2**20), err.read(8*2**20)
        if out.read(1) or err.read(1) or proc.returncode < 0:
            raise Review('Prüfung abgebrochen')
        return proc.returncode,data,log


def number(value):
    try:
        n = float(value)
        return n if 0<n<10**8 else 0
    except (TypeError,ValueError):
        return 0


def check(ctx,fd,suffix,expected=0,fresh=False):
    gate(ctx)
    meta = os.fstat(fd)
    if not stat.S_ISREG(meta.st_mode) or not fresh and time.time()-meta.st_mtime < 600:
        raise Review('Datei noch nicht stabil')
    data = dict(stamp=stamp(meta),size=meta.st_size,sha=checksum(ctx,fd),
                duration=0,streams=[],chapters=[],decoded=0,status='zero')
    if not meta.st_size:
        data['status']='zero'
    elif (probe:=run(ctx,fd,suffix,'probe'))[0]:
        if not BAD.search(probe[2]) and not CUT.search(probe[2]):
            raise Review('FFprobe-Ergebnis unklar')
        data['status']='cut' if CUT.search(probe[2]) else 'container'
    else:
        obj=json.loads(probe[1])
        for s in obj['streams']:
            data['streams'].append([s.get(k) for k in ('codec_type','codec_name','width','height','channels','sample_rate')] +
                [s.get('tags',{}).get('language','und'),s.get('tags',{}).get('title',''),s.get('disposition',{})])
        data['chapters']=[[round(number(c.get('start_time')),2),round(number(c.get('end_time')),2),
                           c.get('tags',{}).get('title','')] for c in obj.get('chapters',[])]
        data['duration']=number(obj['format'].get('duration'))
        if not any(s[0]=='video' and not s[-1].get('attached_pic') for s in data['streams']):
            raise Review('Keine prüfbare Bildspur')
        rc,raw,err=run(ctx,fd,suffix,'decode')
        progress=re.findall(rb'out_time_us=(\d+)',raw)
        data['decoded']=number(progress[-1])/1e6 if progress else 0
        log=probe[2]+err
        if rc and not BAD.search(err) and not CUT.search(err):
            raise Review('Decoder oder Lesefehler prüfen')
        if CUT.search(log):
            data['status']='cut'
        elif BAD.search(log):
            data['status']='decode'
        elif not data['decoded'] or b'progress=end' not in raw or not data['duration']:
            raise Review('Vollständigkeit unklar')
        elif (data['decoded']+max(3,data['duration']*.02)<data['duration'] or
              data['decoded']+max(15,expected*.05)<expected):
            data['status']='short'
        elif re.search(rb'non.monoton|invalid.*timestamp|broken.*index|timestamps are unset|invalid cues',log,re.I):
            data['status']='index'
        else:
            data['status']='ok'
    if stamp(os.fstat(fd)) != data['stamp']:
        raise Review('Datei während Prüfung geändert')
    return data


def sidecars(directory,name):
    result={}
    with os.scandir(directory) as entries:
        for i,e in enumerate(entries):
            if i>=4096:
                raise Review('Begleitdateien nicht vollständig prüfbar')
            if e.name==name or e.name.startswith('.ba63-') or Path(e.name).suffix.lower() in FORMATS:
                continue
            meta=e.stat(follow_symlinks=False)
            if stat.S_ISDIR(meta.st_mode):
                continue
            if not stat.S_ISREG(meta.st_mode):
                raise Review('Unsichere Begleitdatei')
            result[e.name]=stamp(meta)
    return result


def same(directory,name,proof):
    return stamp(os.stat(name,dir_fd=directory,follow_symlinks=False))==proof


FLAGS=os.O_RDWR|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW


def backup_files(ctx,folder,extras,backup):
    for name,st in extras.items():
        gate(ctx)
        with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=folder),'rb') as src, \
             os.fdopen(os.open(name,FLAGS,0o600,dir_fd=backup),'w+b') as out:
            if stamp(os.fstat(src.fileno()))!=st:
                raise Review('Begleitdatei geändert')
            h=checksum(ctx,src.fileno(),out)
            out.flush()
            os.fsync(out.fileno())
            if checksum(ctx,out.fileno())!=h:
                raise Review('Sicherung unvollständig')


def stage(ctx,opts,fd,before,suffix,out,replacement,approved):
    if replacement:
        with read(local(replacement,opts)) as src:
            if stamp(os.fstat(src))!=approved['stamp'] or checksum(ctx,src,out)!=approved['sha']:
                raise Review('Ersatzdatei geändert')
        out.flush()
    elif before['status']!='index' or run(ctx,fd,suffix,'remux',out)[0]:
        raise Review('Container konnte nicht verlustfrei erneuert werden')
    os.fsync(out.fileno())
    after=check(ctx,out.fileno(),suffix,fresh=True)
    if after['status']!='ok' or after['sha']==before['sha']:
        raise Review('Austauschprüfung fehlgeschlagen')
    if replacement:
        if after['sha']!=approved['sha']:
            raise Review('Kopie stimmt nicht überein')
    else:
        if any(before[k]!=after[k] for k in ('streams','chapters')) or abs(before['duration']-after['duration'])>1:
            raise Review('Spuren, Kapitel oder Laufzeit verändert')
        a,b=(run(ctx,f,suffix,'packets') for f in (fd,out.fileno()))
        if a[0] or b[0] or not a[1] or a[1]!=b[1]:
            raise Review('Abweichende Nutzdaten')
    return after


def swap(ctx,opts,path,before,replacement=None,approved=None):
    """Same-volume rollback copy plus independent sidecars before atomic replacement."""
    gate(ctx)
    dest=writer(local(path,opts),opts)
    suffix=path.suffix.lower()
    if suffix not in ('.mkv','.mp4') or before['stamp'][-1]!=1:
        raise Review('Nur unabhängige MKV/MP4-Dateien austauschen')
    with read(dest.parent,True) as folder,read(dest) as fd:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        meta=os.fstat(fd)
        if stamp(meta)!=before['stamp'] or not same(folder,dest.name,before['stamp']):
            raise Review('Schreibpfad und geprüfte Datei stimmen nicht überein')
        extras=sidecars(folder,dest.name)
        size=approved['size'] if replacement else meta.st_size
        space=os.fstatvfs(folder)
        if space.f_bavail*space.f_frsize<size*1.15+sum(s[2] for s in extras.values())+128*2**20:
            raise Review('Zu wenig Platz für die Arbeitskopie')
        label='.ba63-'+secrets.token_hex(16)
        tmp=label+'.tmp'
        with os.fdopen(os.open(tmp,FLAGS,0o600,dir_fd=folder),'w+b') as out:
            try:
                after=stage(ctx,opts,fd,before,suffix,out,replacement,approved)
                if (meta.st_uid,meta.st_gid)!=(os.fstat(out.fileno()).st_uid,os.fstat(out.fileno()).st_gid):
                    os.fchown(out.fileno(),meta.st_uid,meta.st_gid)
                os.fchmod(out.fileno(),stat.S_IMODE(meta.st_mode)&0o777)
                os.fsync(out.fileno())
                staged=stamp(os.fstat(out.fileno()))
                gate(ctx)
                os.mkdir(label,0o700,dir_fd=folder)
                backup=os.open(label,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=folder)
                try:
                    backup_files(ctx,folder,extras,backup)
                    if not same(folder,dest.name,before['stamp']) or not same(folder,tmp,staged):
                        raise Review('Original oder Arbeitskopie geändert')
                    os.link(dest.name,dest.name+'.bak',src_dir_fd=folder,dst_dir_fd=backup,follow_symlinks=False)
                    os.fsync(backup)
                    os.fsync(folder)
                    gate(ctx)
                    linked=stamp(os.fstat(fd))
                    if (linked[-1]!=2 or linked[:4]!=before['stamp'][:4] or not same(folder,dest.name,linked)
                            or not same(backup,dest.name+'.bak',linked) or not same(folder,tmp,staged)
                            or extras!=sidecars(folder,dest.name)):
                        raise Review('Austausch nicht mehr sicher')
                    os.replace(tmp,dest.name,src_dir_fd=folder,dst_dir_fd=folder)
                    os.fsync(folder)
                    if not same(folder,dest.name,stamp(os.fstat(out.fileno()))) or extras!=sidecars(folder,dest.name):
                        raise Review('Austausch nachkontrollieren')
                    return dict(sha=after['sha'],backup=label,sidecars=len(extras),proof=after)
                finally:
                    os.close(backup)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    if os.stat(tmp,dir_fd=folder,follow_symlinks=False).st_ino==os.fstat(out.fileno()).st_ino:
                        os.unlink(tmp,dir_fd=folder)
