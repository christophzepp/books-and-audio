"""Incremental, opt-in library maintenance. See PARITY31-BEETS.md (Tubifarry MIT)."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import tempfile
import time

from beets31 import check,mapped,revision
import music_audio as audio
from music_audio import Review

STATE="beets31.scans"
TX="beets31.receipt."


def status(db):
    return {k:{key:x for key,x in v.items() if key not in ("stack","scope")}
            for k,v in db.get(STATE,{}).items()}


def receipts(db):
    return [{key:v for key,v in db.get(k).items() if key in ("id","name","at","state","action")}
            for (k,) in db.db.execute("SELECT k FROM meta WHERE k LIKE ? ORDER BY rowid DESC LIMIT 50",(TX+"%",))]


def start(db,cfg,op,now):
    scans=db.get(STATE,{})
    old=scans.get(op,{})
    check(not old.get("stack") or old["scope"]!=revision(cfg),"Prüfung läuft bereits")
    scans[op]=dict(start=now,scope=revision(cfg),stack=[["",""]],done=0,changed=0,skipped=0,errors=0)
    db.put(STATE,scans)
    return dict(queued=op)


@contextmanager
def directory(root,rel):
    if str(rel) in ("","."):
        fd=os.open(root,os.O_NOFOLLOW|os.O_DIRECTORY|os.O_RDONLY)
        try:
            yield fd
        finally:
            os.close(fd)
    else:
        with audio.opened(root,Path(rel),directory=True) as fd:
            yield fd


def next_file(root,stack):
    # One small directory step per iteration. No in-memory library listing or GUI disk scans.
    for _ in range(16):
        if not stack:
            return None
        folder,last=stack[-1]
        try:
            with directory(root,folder) as fd:
                with os.scandir(fd) as entries:
                    name=min((e.name for e in entries if not e.name.startswith(".") and
                              e.name>last and e.name.isprintable()),default=None)
                if name is None:
                    stack.pop()
                    continue
                stack[-1][1]=name
                meta=os.stat(name,dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError:
            stack.pop()
            continue
        rel=Path(folder)/name
        if stat.S_ISDIR(meta.st_mode) and len(stack)<16 and root.stat().st_dev==meta.st_dev:
            stack.append([str(rel),""])
        elif stat.S_ISREG(meta.st_mode) and rel.suffix.lower() in (".mp3",".flac"):
            return rel
    return None


def identity(path):
    st=path.stat()
    return [st.st_dev,st.st_ino]


def signature(fd,name):
    try:
        meta=os.stat(name,dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:
        return None
    check(stat.S_ISREG(meta.st_mode) and meta.st_nlink==1 and not meta.st_mode & 0o7000,
          "Verknüpfte oder geschützte Datei")
    return audio.stamp(meta)


def publish(fd,name,expected,source,opts,ctx):
    # The source and target can be on different disks. Always stage beside the target.
    tmp=".ba31-"+secrets.token_hex(16)
    try:
        with os.fdopen(os.open(tmp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,
                               0o600,dir_fd=fd),"wb") as out,source.open("rb") as src:
            shutil.copyfileobj(src,out,262144)
            out.flush()
            if opts:
                os.fchown(out.fileno(),opts[0],opts[1])
                os.fchmod(out.fileno(),opts[2])
            os.fsync(out.fileno())
        check(ctx["media_allowed"]() and signature(fd,name)==expected,"Ziel hat sich geändert")
        if expected is None:
            os.link(tmp,name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
        else:
            os.replace(tmp,name,src_dir_fd=fd,dst_dir_fd=fd)
    finally:
        try:
            os.unlink(tmp,dir_fd=fd)
        except FileNotFoundError:
            pass
    os.fsync(fd)


def journal(ctx):
    base=Path(ctx["root"])/"beets31-backups"
    base.mkdir(exist_ok=True,mode=0o700)
    check(base.is_dir() and not base.is_symlink() and not base.stat().st_mode & 0o077)
    return base


def commit(db,ctx,alias,root,rel,source,expected,action):
    uid=secrets.token_hex(16)
    backup=journal(ctx)/uid
    after=audio.sha256_file(source)
    with directory(root,rel.parent) as fd:
        check(signature(fd,rel.name)==expected,"Bestand seit Prüfung geändert")
        before=opts=None
        if expected:
            before=audio.copy_checked(root,rel,backup,expected)
            if before==after:
                backup.unlink()
                return False
            meta=os.stat(rel.name,dir_fd=fd,follow_symlinks=False)
            opts=[meta.st_uid,meta.st_gid,stat.S_IMODE(meta.st_mode)]
            with directory(backup.parent,"") as d:
                os.fsync(d)
        row=dict(id=uid,name=rel.name,rel=str(rel),alias=alias,root=identity(root),before=before,
                 after=after,opts=opts,at=int(time.time()),state="prepared",action=action)
        db.put(TX+uid,row)
        publish(fd,rel.name,expected,source,opts,ctx)
        with audio.opened(root,rel) as f:
            with os.fdopen(os.dup(f),"rb") as actual:
                check(hashlib.file_digest(actual,"sha256").hexdigest()==after,"Rückleseprüfung fehlgeschlagen")
        row["state"]="done"
        db.put(TX+uid,row)
    return True


def undo(db,ctx,uid):
    import re
    check(ctx["media_allowed"]() and not db.pending() and re.fullmatch("[a-f0-9]{32}",uid))
    row=db.get(TX+uid)
    check(row and row["state"] in ("done","prepared"))
    root=mapped("@"+row["alias"],touch=True)
    check(identity(root)==row["root"],"Bibliotheksverzeichnis hat sich geändert")
    rel=Path(row["rel"])
    with directory(root,rel.parent) as fd:
        before=signature(fd,rel.name)
        current=None
        if before:
            with audio.opened(root,rel) as f,os.fdopen(os.dup(f),"rb") as src:
                current=hashlib.file_digest(src,"sha256").hexdigest()
        if current!=row["before"]:
            check(current==row["after"] and before==signature(fd,rel.name) and ctx["media_allowed"](),
                  "Spätere Änderung bleibt erhalten")
            if row["before"]:
                backup=journal(ctx)/uid
                check(not backup.is_symlink() and backup.stat().st_nlink==1 and
                      audio.sha256_file(backup)==row["before"],"Sicherung hat sich geändert")
                publish(fd,rel.name,before,backup,row["opts"],ctx)
            else:
                check(rel.suffix in (".lrc",".elrc",".txt",".yaml",".ttml"))
                os.unlink(rel.name,dir_fd=fd)
                os.fsync(fd)
        row["state"]="restored"
        db.put(TX+uid,row)
    return dict(restored=True)


def edits(proof):
    import care25_art
    from care25_tags import safe_tags
    from discovery25_beets import IDS
    tags=proof["tags"]
    release,recording,position=(tags[k] for k in IDS)
    check(release and recording and position,"MusicBrainz-Kennungen unvollständig")
    album=care25_art.release(release)
    tracks=[t for t in album["tracks"] if t["id"]==position and t["recording"]==recording]
    check(len(tracks)==1 and album["id"]==release,"Nicht eindeutige Ausgabe")
    t=tracks[0]
    check(t["duration"] and abs(t["duration"]/1000-proof["samples"]/proof["rate"])<=2,
          "Abweichende Laufzeit")
    values=safe_tags(dict(album=album["title"],albumartist=album["artist"],title=t["title"],
                          artist=t["artist"],discnumber=str(t["disc"]),tracknumber=str(t["track"])))
    return {k:v for k,v in values.items() if v and tags.get(k)!=v}


def process(db,ctx,cfg,op,root,rel):
    import care24_lyrics
    import discovery25_beets as beets
    import care25_library as lib
    check(lib.profile(db)["online"] and db.config["enabled"],"Online-Abfrage deaktiviert")
    with directory(root,rel.parent) as fd:
        sig=signature(fd,rel.name)
        check(sig is not None)
        with tempfile.TemporaryDirectory(dir=journal(ctx)) as work:
            scratch=Path(work)
            temp=scratch/("work"+rel.suffix.lower())
            audio.copy_checked(root,rel,temp,sig,limit=min(2**30,db.config["max_mb"]*1048576))
            proof=audio.verify_copy(temp)
            if op=="retag":
                changes=edits(proof)
                if not changes:
                    return False
                ids=tuple(proof["tags"][k] for k in beets.IDS)
                retained=beets._retained(temp,changes)
                beets._run(scratch,temp,ids,changes)
                beets._check_contents(temp,proof,changes)
                check(beets._retained(temp,changes)==retained,"Andere Metadaten verändert")
            else:
                pref=care24_lyrics.settings(db)
                kind=pref["format"]
                check(kind in ("txt","lrc","elrc","yaml","ttml"))
                side=rel.with_suffix("."+kind)
                prior=signature(fd,side.name)
                if prior and not cfg["replace"] and not cfg["embed"]:
                    return False
                meta=dict(proof["tags"],duration=round(proof["samples"]/proof["rate"]))
                quality,lines,_,exact=care24_lyrics.select(db,ctx,meta,True)
                check(exact and (quality or kind in ("txt","yaml")),"Keine sichere Textzuordnung")
                text=care24_lyrics.export(lines,kind,meta)
                check(text.strip() and len(text.encode())<=262144 and signature(fd,rel.name)==sig)
                side_changed=False
                if not prior or cfg["replace"]:
                    dest=scratch/("side."+kind)
                    dest.write_text(text,encoding="utf-8")
                    side_changed=commit(db,ctx,cfg["root"],root,side,dest,prior,op)
                if not cfg["embed"]:
                    return side_changed
                result=audio.edit_copy(temp,dict(file=temp.name),dict(lyrics=True,cover=False,gain=False,
                    tags=False,convert=False),proof,scratch,Path("."),{},external=dict(lyrics=text))
                if not result.get("lyrics"):
                    return side_changed
                check(audio.verify_copy(temp)["pcm"]==proof["pcm"],"Audiodaten verändert")
            return commit(db,ctx,cfg["root"],root,rel,temp,sig,op)


def tick(db,ctx,cfg,now):
    scans=db.get(STATE,{})
    for op,interval in (("retag",cfg["hours"]*3600),("lyrics",cfg["days"]*86400)):
        if not cfg[op]:
            continue
        state=scans.get(op,{})
        if not state.get("stack") or state["scope"]!=revision(cfg):
            if not interval or now-state.get("end",0)<interval:
                continue
            start(db,cfg,op,now)
            scans=db.get(STATE,{})
            state=scans[op]
        if state.get("retry",0)>now:
            continue
        try:
            root=mapped("@"+cfg["root"],touch=True)
            check(identity(root)==state.setdefault("root",identity(root)),"Mount seit Beginn geändert")
            rel=next_file(root,state["stack"])
            if rel:
                state["done"]+=1
                state["last"]=rel.name
                if process(db,ctx,cfg,op,root,rel):
                    state["changed"]+=1
                else:
                    state["skipped"]+=1
            if not state["stack"]:
                state["end"]=now
        except Exception as exc:
            state["errors"]+=1
            state["error"]=str(exc)[:180] if isinstance(exc,Review) else "Prüfung nicht bestätigt"
            if not state.get("root") or state["errors"]%10==0:
                state["retry"]=now+1800
        db.put(STATE,scans)
