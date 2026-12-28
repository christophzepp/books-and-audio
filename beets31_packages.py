"""Offline system dependencies for the Beets child only. Never run maintainer scripts."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile


def install():
    import beets_runtime25 as runtime
    if not os.getenv("BA_BEETS31_SYSTEM"):
        return
    src = runtime.trusted(os.environ["BA_BEETS31_SYSTEM"], directory=True)
    spec = runtime.trusted(src / "packages.json")
    if spec.stat().st_size>65536:
        raise ValueError("Paketliste zu groß")
    data=spec.read_bytes()
    archive=json.loads(data)
    if type(archive) is not dict or not 1<=len(archive)<=80:
        raise ValueError("Paketliste prüfen")
    root=runtime.root()/"system31"
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    runtime.trusted(root,directory=True)
    ident=hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory(dir=root) as temp:
        dest=Path(temp)/"root"
        dest.mkdir()
        if not (root/ident).exists():
            remain=1024**3
            for name,checksum in archive.items():
                if not re.fullmatch(r"[a-zA-Z0-9][A-Za-z0-9_.+~-]{0,160}\.(?:deb|tar\.gz)",name):
                    raise ValueError("Nur lokale Pakete zulässig")
                source=runtime.trusted(src/name)
                with source.open("rb") as package:
                    if source.stat().st_size>512*1024**2 or hashlib.file_digest(package,"sha256").hexdigest()!=checksum:
                        raise ValueError("Paketprüfsumme abweichend")
                    package.seek(0)
                    if name.endswith(".deb"):
                        with tempfile.TemporaryFile(dir=temp) as stream:
                            subprocess.run(["dpkg-deb","--fsys-tarfile","-"],stdin=package,stdout=stream,
                                           stderr=subprocess.DEVNULL,timeout=60,check=True)
                            stream.seek(0)
                            remain=extract(stream,dest,remain)
                    else:
                        remain=extract(package,dest,remain)
            dest.rename(root/ident)
        runtime.trusted(root/ident,directory=True)
        marker=Path(temp)/"active"
        marker.write_text(ident)
        marker.replace(root/"active")


def extract(stream,dest,remain):
    links=[]
    with tarfile.open(fileobj=stream,mode="r|*") as archive:
        for i,info in enumerate(archive):
            name=Path(info.name)
            if i>=50000 or name.is_absolute() or ".." in name.parts:
                raise ValueError("Ungültiger Paketpfad")
            if info.isdir() or not name.parts or name.parts[0] not in ("lib","lib64","bin","usr"):
                continue
            if name.parts[0]=="usr" and (len(name.parts)<2 or name.parts[1] not in ("bin","lib","lib64","share")):
                continue
            target=dest/name
            if target.resolve()!=target.absolute().resolve().parent/target.name or not target.resolve().is_relative_to(dest.resolve()):
                raise ValueError("Ungültiger Paketpfad")
            target.parent.mkdir(parents=True,exist_ok=True)
            if info.issym():
                # Materialize aliases as independent files. Never create links.
                ref=(target.parent/info.linkname).resolve()
                if not ref.is_relative_to(dest.resolve()):
                    raise ValueError("Ungültiges Linkziel")
                links.append((target,ref))
                continue
            remain-=info.size
            if not info.isfile() or remain<0 or info.size<0:
                raise ValueError("Pakettyp oder Speicherbedarf prüfen")
            with archive.extractfile(info) as inp, target.open("xb") as out:
                shutil.copyfileobj(inp,out,262144)
            target.chmod(0o700 if info.mode & 0o111 else 0o600)
    while links:
        waiting=[]
        for target,ref in links:
            if not ref.is_file():
                waiting.append((target,ref))
                continue
            remain-=ref.stat().st_size
            if remain<0:
                raise ValueError("Paket zu groß")
            with ref.open("rb") as inp,target.open("xb") as out:
                shutil.copyfileobj(inp,out,262144)
            target.chmod(stat.S_IMODE(ref.stat().st_mode))
        if len(waiting)==len(links):
            raise ValueError("Fehlendes Paketlinkziel")
        links=waiting
    return remain


def env():
    import beets_runtime25 as runtime
    if not os.getenv("BA_BEETS31_SYSTEM"):
        return {}
    root=runtime.root()/"system31"
    tag=runtime.trusted(root/"active").read_text()
    if not re.fullmatch("[a-f0-9]{64}",tag):
        raise ValueError("Systempakete prüfen")
    base=runtime.trusted(root/tag,directory=True)
    libs=[base/name for name in ("usr/lib","lib","usr/lib64","lib64")]
    libs+=[x for d in libs for x in d.glob("*-linux-gnu") if x.is_dir()]
    return {"PATH":os.pathsep.join([str(base/"usr/bin"),str(base/"bin"),os.getenv("PATH","/usr/bin:/bin")]),
            "LD_LIBRARY_PATH":os.pathsep.join(map(str,libs))}
