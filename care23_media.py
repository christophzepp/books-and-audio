"""Render bounded, user-requested snippets strictly from verified NVMe copies."""
import base64
import os
import stat
import subprocess
import hashlib
import re

import music_metadata
from music_audio import Review, tool
from care23_beets import source
from third_party.care.beets.peaks import audio_peaks


def identifiers(path):
    """Optional labels and Spotify entity references, independent of the import proof."""
    import mutagen
    result={}
    try:
        tags=mutagen.File(path).tags
        if not tags:
            return result
        for key in ('label','publisher','organization','TPUB','TXXX:LABEL'):
            if key in tags:
                label=str(tags[key][0]).strip()
                if label and label.isprintable() and len(label)<=200:
                    result['label']=label
                    break
        for kind in ('album','track','artist'):
            for suffix in ('spotify_'+kind+'_id','spotify'+kind+'id','spotify '+kind+' id'):
                for key in (suffix,'TXXX:'+suffix,'TXXX:'+suffix.upper()):
                    if key not in tags:
                        continue
                    value=str(tags[key][0]).strip().removeprefix('spotify:'+kind+':')
                    if re.fullmatch('[a-zA-Z0-9]{22}',value):
                        result['spotify_'+kind]=value
    except (OSError,ValueError,TypeError,KeyError,IndexError,mutagen.MutagenError):
        return {}
    return result


def _ffmpeg(args,data):
    try:
        # Fixed scenarios below specify one audio stream with an explicit length or one small RGB frame.
        command = [tool('ffmpeg'),'-hide_banner','-nostdin','-loglevel','error','-xerror','-threads','1',
                   '-max_alloc','16777216','-protocol_whitelist','pipe', *args]
        return subprocess.run(command, input=data, stderr=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              timeout=12, check=True).stdout
    except (OSError,subprocess.SubprocessError):
        raise Review('Vorschau nicht verfügbar oder Zeitlimit erreicht') from None


def render(db,p,action,managed=None):
    row = managed[1] if managed else source(db,p.get('id'))
    if row.get('status')!='inspected' or row.get('ext') not in ('.flac','.mp3') or not row.get('hash'):
        raise Review('Nur geprüfte, unabhängige Arbeitskopien abspielen')
    path = managed[0] if managed else music_metadata.path_of(row)
    fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as file:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1 or meta.st_size!=row['size']:
            raise Review('Kopie nicht mehr unabhängig')
        sha = hashlib.sha256()
        for chunk in iter(lambda:file.read(262144),b''):
            sha.update(chunk)
        if sha.hexdigest()!=row['hash']:
            raise Review('Kopie hat sich verändert')
        file.seek(0)
        if action=='cover':
            import mutagen
            audio = mutagen.File(file)
            pictures = audio.pictures if row['ext']=='.flac' else audio.tags.getall('APIC') if audio.tags else []
            # Beets-Flask library/artwork.py. Cover count and index over supported images.
            pictures = sorted((pic for pic in pictures if len(pic.data) <= 5*1024*1024 and
                               pic.data.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n'))),
                              key=lambda pic: pic.type != 3)
            index = p.get('index', 0)
            if type(index) is not int or not 0 <= index < len(pictures):
                raise Review('Kein eingebettetes Cover an dieser Position')
            image = pictures[index].data
            if not image or len(image)>5*1024*1024 or not image.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                raise Review('Kein eingebettetes JPEG- oder PNG-Cover bis 5 MiB')
            size = 180
            frame = _ffmpeg(['-f','image2pipe','-i','pipe:0','-frames:v','1','-vf',
                     'scale=180:180:force_original_aspect_ratio=decrease,pad=180:180:(ow-iw)/2:(oh-ih)/2',
                     '-f','rawvideo','-pix_fmt','rgba','pipe:1'],image)
            if len(frame)!=size*size*4:
                raise Review('Cover konnte nicht vollständig gelesen werden')
            return dict(size=size,count=len(pictures),index=index,rgba=base64.b64encode(frame).decode('ascii'))
        offset = p.get('offset',0)
        proof = row['proof']
        if type(offset) is not int or offset<0 or offset*proof['rate']>=proof['samples']:
            raise Review('Startposition außerhalb der Aufnahme')
        try:
            # stdin is a regular, seekable file descriptor. No user-controlled URI enters ffmpeg.
            command = [tool('ffmpeg'),'-nostdin','-hide_banner','-loglevel','error','-threads','1',
                       '-protocol_whitelist','file','-ss',str(offset),'-f',row['ext'][1:],
                       '-i','/dev/stdin','-map','0:a:0','-t','15','-ac','1','-ar','22050','-f','s16le','pipe:1']
            out = subprocess.run(command,stdin=file,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                 timeout=12,check=True).stdout
        except (OSError,subprocess.SubprocessError):
            raise Review('Hörprobe konnte nicht erstellt werden') from None
        if not 0<len(out)<=15*22050*2 or len(out)%2:
            raise Review('Hörprobe außerhalb der unterstützten Länge')
        if action=='peaks':
            return dict(peaks=audio_peaks(out))
        return dict(rate=22050,pcm=base64.b64encode(out).decode('ascii'),peaks=audio_peaks(out))
