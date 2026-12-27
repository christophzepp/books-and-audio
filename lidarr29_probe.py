"""Paired, read-only shadow probes. Only the host helper uses Docker, never the app."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import time
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

AUDIO = {"sab": "/api", "tidarr": "/api/sabnzbd/api"}
LABELS = {"sab": "SABnzbd", "tidarr": "Tidarr"}
MAX = 16 * 1024 * 1024


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read(host, port, path, key):
    conn = http.client.HTTPConnection(host, port, timeout=60)
    try:
        conn.request("GET", path, headers={"X-Api-Key": key} if key else {})
        res = conn.getresponse()
        data = res.read(MAX + 1)
        if res.status != 200 or len(data) > MAX or res.length not in (0, None):
            raise ValueError("No complete response")
        return data
    finally:
        conn.close()


def query(source, mode, key):
    if source not in AUDIO or mode not in ("queue","history"):
        raise ValueError
    return AUDIO[source] + "?" + urlencode(dict(mode=mode, start=0, limit=60, output="json", apikey=key))


def audio_result(mode, body):
    # Durations and throughput counters change between requests. Preserve job order and paths.
    rows = json.loads(body)[mode]["slots"]
    if not isinstance(rows, list) or len(rows) > 20000:
        raise ValueError
    result = []
    for row in rows:
        if (not isinstance(row,dict) or not all(isinstance(row.get(k),str) and row[k].strip()
                for k in ("status","nzo_id"))):
            raise ValueError
        result.append([row.get(k) for k in ("nzo_id","status","storage","category","name","filename","fail_message")])
    return {"count":len(result),"digest":fingerprint(result)}


def xml_result(kind, raw):
    root = ET.fromstring(raw)
    if kind == "caps":
        searching = root.find("searching")
        if (root.tag != "caps" or searching is None or root.find(".//error") is not None
                or not any(c.tag in ("search","music-search","audio-search")
                           and c.get("available") in ("yes","no") for c in searching)):
            raise ValueError
        return len(searching), fingerprint([(c.tag, c.attrib) for c in searching])
    if root.tag != "rss" or root.find("channel") is None or root.find(".//error") is not None:
        raise ValueError
    items = []
    for row in root.findall("channel/item"):
        enc = row.find("enclosure")
        if (not (row.findtext("title") or "").strip() or not (row.findtext("guid") or "").strip()
                or enc is None or not enc.get("length","").isdigit() or int(enc.get("length"))<=0
                or not enc.get("type","").strip()):
            raise ValueError
        items.append(([row.findtext(k) for k in ("title","guid","category","description","link")],
                      enc.get("length"),enc.get("type"),[c.attrib for c in row.findall("{*}attr")]))
    return len(items), fingerprint(items)


def probes(root):
    p = root/"probes.json"
    if not p.exists():
        return []
    if p.is_symlink() or p.stat().st_size>8192:
        raise ValueError
    pairs=json.loads(p.read_bytes())
    if not isinstance(pairs,list) or len(pairs)>6:
        raise ValueError
    for row in pairs:
        if not isinstance(row,list) or len(row)!=2 or not all(isinstance(s,str) and 0<len(s.strip())<=150 for s in row):
            raise ValueError
    return pairs


def check(ops, profile, secrets):
    from lidarr29 import PORTS
    root = ops.root/"lidarr29"
    checks=[]
    states=set()
    def add(name,state,detail):
        states.add(state)
        checks.append(dict(name=name,passed=state=="match",detail=detail))
    def pair(name, kind, query):
        path="/api/lidarr?"+urlencode(query)
        key=secrets["tidarr_key"]
        try:
            with ThreadPoolExecutor(2) as pool:
                old=pool.submit(read,"lidarr-tidarr",8080,path,key)
                current=pool.submit(read,"127.0.0.1",PORTS["indexer"],path,key)
                a,b=(xml_result(kind,f.result()) for f in (old,current))
            add(name,"match" if a==b else "different",
                f"Bisher {a[0]} · integriert {b[0]}"+(" · gleiche Merkmale" if a==b else " · Ergebnisse weichen ab"))
            return a[0] if a==b else 0
        except Exception:
            add(name,"error","Kein gültiges Antwortpaar erhalten.")
            return 0
    pair("Suchfunktionen","caps",dict(t="caps"))
    found=text_found=0
    for i,(artist,album) in enumerate(probes(root),1):
        params=dict(t="music",artist=artist,album=album,cat="3000,3010,3040")
        found+=pair(f"Albumsuche {i}","music",params)
        text_found+=pair(f"Freitextsuche {i}","search",dict(t="search",q=artist+" "+album))
    if not found or not text_found:
        add("Suchtreffer","incomplete","Album- und Freitextsuche benötigen jeweils mindestens einen gemeinsamen Treffer.")
    ref={}
    replay={}
    try:
        path=root/"reference.json"
        if path.is_file() and not path.is_symlink() and path.stat().st_size<16384:
            doc=json.loads(path.read_bytes())
            if 0<=ops.clock()-doc["at"]<=300 and doc["revision"]==profile["revision"]:
                candidate=doc["results"]
                if isinstance(candidate,dict) and all(
                    isinstance(v,dict) and type(v.get("count")) is int and 0<=v["count"]<=20000
                    and isinstance(v.get("digest"),str) and re.fullmatch("[a-f0-9]{64}",v["digest"])
                    for v in candidate.values()):
                    ref=candidate
                    if isinstance(doc.get("replay"),dict):
                        replay=doc["replay"]
    except (OSError,ValueError,TypeError,KeyError):
        pass
    for source in AUDIO:
        for mode,label in (("queue","Warteschlange"),("history","Verlauf")):
            name=LABELS[source]+" · "+label
            key=secrets.get(source+"_key")
            expected=ref.get(source+"-"+mode)
            if not key or not expected:
                add(name,"incomplete","Aktuelle Referenz aus Lidarr und Schlüssel für den Vergleich erforderlich.")
                continue
            try:
                current=audio_result(mode,read("127.0.0.1",PORTS[source],query(source,mode,key),None))
                same=current==expected
                add(name,"match" if same else "different",f"Bisher {expected['count']} · integriert {current['count']}"+
                    (" · gleiche Aufträge und Freigaben" if same else " · Aufträge oder Freigaben weichen ab"))
            except Exception:
                add(name,"error","Der integrierte Prüfdienst liefert keine auswertbare Antwort.")
        if ref.get(source+"-history",{}).get("count")==0 or source in replay:
            entry=replay.get(source)
            old=entry.get("old") if isinstance(entry,dict) else None
            valid=(isinstance(old,dict) and type(old.get("cases")) is int and old["cases"]>=6
                   and isinstance(old.get("digest"),str) and re.fullmatch("[a-f0-9]{64}",old["digest"]))
            new=entry.get("new") if isinstance(entry,dict) else None
            title=LABELS[source]+" · isolierter Dateitest"
            if valid and old==new and type(new.get("cases")) is int:
                add(title,"match",f"{old['cases']} identische Testfälle in beiden Laufzeitumgebungen.")
            elif valid and new:
                add(title,"different","Die Dateitests weichen voneinander ab.")
            else:
                add(title,"incomplete","Ein leerer Verlauf reicht als Nachweis nicht aus.")
    state=next(s for s in ("error","different","incomplete","match") if s in states)
    return dict(state=state,checks=checks)


def capture(keys, revision, target, *, live=False, replay=None):
    """Host only. Old gate permits requests from Lidarr's actual IP exclusively."""
    import subprocess
    import tempfile
    results={}
    for source in AUDIO:
        host="books-audio-quellen" if live else "lidarr-audio"
        port=(8981 if live else 8080)+(source=="tidarr")
        for mode in ("queue","history"):
            url=f"http://{host}:{port}"+query(source,mode,keys[source+"_key"])
            cmd=["docker","exec","-i","lidarr","curl","--disable","-fsS","--noproxy","*",
                 "--max-time","70","--max-filesize",str(MAX),"--config","-"]
            resp=subprocess.run(cmd,input=('url = "'+url+'"\n').encode(),capture_output=True,timeout=80)
            if resp.returncode or len(resp.stdout)>MAX:
                raise RuntimeError(f"{source} {mode} unavailable")
            results[source+"-"+mode]=audio_result(mode,resp.stdout)
    doc=dict(results=results,at=time.time(),revision=revision)
    if replay is not None:
        doc["replay"]=replay
    if target is not None:
        with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as out:
            out.write(json.dumps(doc).encode())
            out.flush()
            os.fsync(out.fileno())
        os.replace(out.name,target)
    return doc



def main():
    """Fetch a reference through Lidarr's approved network identity, without a Docker socket in Books & Audio."""
    import argparse
    parser=argparse.ArgumentParser(description="Vergleichsdaten des bisherigen Audio-Filters lesen.")
    parser.add_argument("--target",type=Path,required=True,help="Zustandsordner lidarr29 auf dem Host")
    parser.add_argument("--revision",type=int,required=True)
    parser.add_argument("--tidarr-key-file",type=Path,required=True)
    parser.add_argument("--sab-key-file",type=Path,required=True)
    parser.add_argument("--replay",type=Path,help="Ergebnisse beider isolierter Dateitests")
    args=parser.parse_args()
    if args.target.is_symlink() or not args.target.is_dir() or args.revision<=0:
        parser.error("Ziel oder Revision ungültig.")
    keys={}
    for source,file in (("tidarr",args.tidarr_key_file),("sab",args.sab_key_file)):
        if not file.is_file() or file.stat().st_size>514 or file.stat().st_mode & 0o077:
            parser.error("Einzelschlüssel nur in geschützten Dateien angeben.")
        value=file.read_text().strip()
        if not re.fullmatch(r"[!-~]{8,512}",value):
            parser.error("Schlüsseldatei prüfen.")
        keys[source+"_key"]=value
    replay=json.loads(args.replay.read_bytes()) if args.replay else None
    doc=capture(keys,args.revision,args.target/"reference.json",replay=replay)
    print({k:v["count"] for k,v in doc["results"].items()})


if __name__=="__main__":
    main()
