"""Manual leaf-file disposal. No background deletion or model execution path.

Adapted from Powarr backend/app/services/deletion_preview.py, integrations/
{bazarr,seerr,sonarr}.py. Immutable snapshots replace ORM identifiers. An Arr
object never stands in for a file. See DISCOVERY24.md.
"""

import json
import secrets
import time
from pathlib import PurePosixPath

import discovery23_powarr as pow
import music_care as care
import discovery25_library as sections
from music22 import require_window
from music_audio import Review, digest
import discovery25_followup as follow
from music_lidarr import origin, positive, request

LEAVES = {
    "Movie": ("radarr", "moviefile", "movie", "movieId"),
    "Episode": ("sonarr", "episodefile", "series", "seriesId"),
    "Audio": ("lidarr", "trackfile", "artist", "artistId"),
}
QUEUE = "disposal24"
LOG = QUEUE + "log"
GRANT = QUEUE + "grant"
PICK = QUEUE + "selection"
EXPLAIN = "reasons25"
PHRASE = "DATEI LÖSCHEN"


def scope(db, ctx):
    return digest([care.profile_scopes(ctx), db.config])


def seal(ctx, obj):
    return ctx["seal"](json.dumps(obj, ensure_ascii=False))


def state(db, ctx):
    key = scope(db, ctx)
    queue = db.get(QUEUE, {})
    log = [r for r in db.get(LOG, []) if r["scope"] == key]
    grant = db.get(GRANT, {})
    return {
        "enabled": grant.get("scope") == key,
        "days": grant.get("days", 7),
        "revision": digest([grant, queue, key]),
        "history": log,
        "bytes": db.get(sections.STATS+key,{}).get('bytes',sum(r["size"] for r in log if r["status"] == "Bestätigt")),
        "daily":db.get(sections.STATS+key,{}).get('daily',{}),
        "rows": [
            {"id": k, "title": v["title"], "due": v["due"], "size": v["size"], "arr": v["arr"],
             "review": v.get("review",""), "reason": ctx["unseal"](v["reason"]) if v.get("reason") else ""}
            for k, v in queue.items()
            if v["scope"] == key
        ],
    }


def fingerprint(service, r, files):
    if len(files) != 1:
        return None
    item = files[0]
    if service == "plex":
        progress = r.get("viewOffset", 0)
        data = [r.get(k) for k in ("ratingKey", "guid", "viewCount", "lastViewedAt", "addedAt", "updatedAt")]
        path, size = item.get("file"), item.get("size")
    else:
        user = r.get("UserData") or {}
        if not user:
            return None
        progress = user.get("PlaybackPositionTicks", 0)
        data = [r.get("Id"), r.get("DateCreated"), user.get("PlayCount"), user.get("LastPlayedDate")]
        path, size = item.get("Path"), item.get("Size")
    if (
        progress
        or not isinstance(path, str)
        or not path.startswith("/")
        or not path.isprintable()
        or ".." in PurePosixPath(path).parts
        or type(size) is not int
        or size <= 0
    ):
        return None
    return {"path": path, "size": size, "stamp": digest([data, path, size])}


def prepare(db, ctx, result, service, rev, p, proofs):
    kind = p["kind"]
    if kind not in LEAVES:
        return
    key = scope(db, ctx)
    policy=p.get('_policy') or sections.summary(db,ctx,p)
    ignored=sections.ignored(ctx,service,kind)
    # Powarr media.py get_stats/list_media exclude pending removals from
    # the list *and* its total. Never send paths or pending payloads to the UI.
    pending=set()
    for row in db.get(QUEUE,{}).values():
        if row['scope']==key:
            saved=json.loads(ctx['unseal'](row['payload']))
            pending.add(saved['id'])
    ignored.update(pending)
    selection = {}
    requested=follow.seerr(ctx) if "seerr" in care.profile_scopes(ctx) and kind in ("Movie","Series","Episode") else set()
    protected=0
    linked=0
    for entry in result["rows"]:
        ident = entry["id"]
        if not ident or ident not in proofs or entry["title"] == "Ausgeblendet":
            continue
        if ident in ignored or entry['score']<policy['config']['minimum']:
            continue
        r, files = proofs[ident]
        if requested and follow.requested(r,kind,requested):
            protected+=1
            continue
        proof = fingerprint(service, r, files)
        if not proof:
            continue
        item = {
            "service": service,
            "section":policy['section'],
            "policy":policy['revision'],
            "kind": kind,
            "page": result["page"],
            "id": ident,
            "title": entry["title"],
            "proof": proof,
            "score": entry["score"],
            "watch": entry["plays"],
            "scope": key,
            "rev": rev,
        }
        token = secrets.token_hex(16)
        entry["selection"] = token
        if policy["config"].get("explain_model") == "off":
            entry["explain_disabled"] = True
        file=db.get(sections.link(db,item))
        if file:
            entry['file']=file
            linked+=1
        selection[token] = seal(ctx, item)
    result.update(requested=protected,linked=linked,eligible=len(selection),auto_reason=policy['config']['auto_reason'])
    if p.get("suggestions") is True:
        # A read-only list must not invalidate an active individual review,
        # hand out write tokens or cause an automatic LLM request.
        result['rows'] = [{k: r[k] for k in ('id','title','parent','plays','bytes','score','duplicate')}
                          for r in result['rows'] if r.get('selection')]
        result.update(auto_reason=False, snapshot=digest([key,policy['revision'],sorted(ignored),
                      p.get("weights"),p.get("rule"),db.get("powRules23",[])]))
        return
    db.put(PICK, {"at": int(time.time()), "rows": selection})


def subtitle_count(row):
    return len(row.get("subtitles") or []) + len(row.get("missing_subtitles") or [])


def guards(ctx, app, parent, scopes):
    count = None
    ident = positive(parent["id"])
    if app not in ("radarr", "sonarr"):
        return count
    if "bazarr" in scopes:
        profile, _ = care._profile(ctx, "bazarr")
        path, args = (
            ("/api/movies", {"radarrid": ident})
            if app == "radarr"
            else ("/api/episodes", {"seriesid": ident})
        )
        require_window(ctx)
        rows = care.api(profile, "bazarr", path, args)["data"]
        if rows:
            count = sum(subtitle_count(r) for r in rows)
    if "seerr" in scopes:
        field = "tmdbId" if app == "radarr" else "tvdbId"
        kind = "movie" if app == "radarr" else "tv"
        expected = positive(parent[field])
        if (kind,field,expected) in follow.seerr(ctx):
            raise Review("Durch Seerr-Anfrage geschützt")
    return count


def inspect(db, ctx, item, ident):
    service, kind = item["service"], item["kind"]
    if item["scope"] != scope(db, ctx):
        raise Review("Verbindungen geändert. Bibliothek neu bewerten.")
    config, rev = care._profile(ctx, service)
    if rev != item["rev"] or config["users"]:
        raise Review("Konten oder Verbindungen geschützt")
    app, resource, group, parent_key = LEAVES[kind]
    cfg, signature = care._profile(ctx, app)
    if cfg["users"]:
        raise Review("Arr-Profil schützt weitere Nutzer")
    require_window(ctx)
    capture = {}
    policy,skipped,families,paths=sections.assess(db,ctx,item)
    if (item.get('policy')!=policy['revision'] or item['score']<policy['config']['minimum']
            or item['id'] in sections.ignored(ctx,service,kind)):
        raise Review('Schutzvorgaben geändert. Bibliothek neu bewerten.')
    pow.library(ctx, service, config,dict(item,_protected=skipped,_families=families,_paths=paths),
                pow.params(pow.WEIGHTS, pow.WEIGHTS), capture=capture)
    source, files = capture.get(item["id"], ({}, []))
    proof = fingerprint(service, source, files)
    if not proof or proof != item["proof"]:
        raise Review("Titel, Wiedergabe oder Dateibeleg hat sich geändert")

    def read(route, params=None):
        require_window(ctx)
        return care.api(cfg, app, "/api/" + care.ARR[app][0] + "/" + route, params)

    target = resource + "/" + str(positive(ident))
    file = read(target)
    if (
        positive(file["id"]) != ident
        or file["path"] != proof["path"]
        or file["size"] != proof["size"]
        or not file.get("dateAdded")
        or care.protected(file, cfg)
    ):
        raise Review("Datei-ID, Pfad, Datum, Schutz oder Größe weichen ab")
    parent_id = positive(file[parent_key])
    parent = read(group + "/" + str(parent_id))
    if (
        parent.get("id") != parent_id
        or parent.get("monitored") is not False
        or care.protected(parent, cfg)
        or not PurePosixPath(proof["path"]).is_relative_to(parent["path"])
        or parent["path"] == "/"
    ):
        raise Review("Überwachter, geschützter oder unklarer Bibliothekseintrag")
    if app == "radarr":
        if parent["movieFileId"] != ident:
            raise Review("Abweichender Film")
    else:
        tracks = read("episode" if app == "sonarr" else "track", {parent_key: parent_id})
        key = "episodeFileId" if app == "sonarr" else "trackFileId"
        linked = [x for x in tracks if x.get(key) == ident]
        if len(linked) != 1 or linked[0].get("monitored") is True or care.protected(linked[0], cfg):
            raise Review("Gemeinsam genutzte, überwachte oder unklare Mediendatei")
        if app == "lidarr":
            album = read("album/" + str(positive(file["albumId"])))
            if album.get("monitored") is not False or care.protected(album, cfg):
                raise Review("Überwachtes oder geschütztes Album")
    if read("queue", {"page": 1, "pageSize": 1})["totalRecords"] != 0:
        raise Review("Warteschlange in Arr noch aktiv")
    subtitles = guards(ctx, app, parent, care.profile_scopes(ctx))
    require_window(ctx)
    if service == "plex":
        sessions = care.api(config, service, "/status/sessions")["MediaContainer"]
        if sessions.get("size") != 0 or sessions.get("Metadata"):
            raise Review("Aktive oder ungeklärte Wiedergaben")
    else:
        sessions = care.api(config, service, "/Sessions")
        if not isinstance(sessions, list) or any(row.get("NowPlayingItem") for row in sessions):
            raise Review("Aktive oder ungeklärte Wiedergaben")
    if item["scope"] != scope(db, ctx) or care.profile_scopes(ctx).get(app) != signature:
        raise Review("Dienstprofil geändert")
    route = "/api/" + care.ARR[app][0] + "/" + target
    result = {
        "title": item["title"],
        "name": PurePosixPath(proof["path"]).name,
        "size": proof["size"],
        "app": app,
        "id": ident,
        "subtitles": subtitles,
        "seerr": "seerr" in care.profile_scopes(ctx),
        "parent":parent_id,"parent_stamp":follow.stamps(app,parent),
        "service": service,
    }
    return dict(result, key=digest([item, ident, result, file, signature, parent_id])), cfg, route


def explanations(db,ctx,result,service,p):
    """Powarr media.py reason list. Giving an explanation cannot select a file."""
    policy=p['_policy']
    kind=p['kind']
    ignored=sections.ignored(ctx,service,kind)
    key=scope(db,ctx)
    offers={}
    if policy["config"].get("explain_model") == "off":
        db.put(EXPLAIN, {})
        return
    for row in result['rows']:
        if not row.get('id') or row['id'] in ignored or row['title']=='Ausgeblendet':continue
        token=secrets.token_hex(16)
        offers[token]=seal(ctx,dict(title=row['title'],kind=kind,id=row['id'],watch=row['plays'],
                                      score=row['score'],size=row['bytes'],section=policy['section'],
                                      service=service,scope=key,policy=policy['revision']))
        row['explain']=token
    db.put(EXPLAIN,dict(at=int(time.time()),rows=offers))


def _explain_policy(ctx, profile, task, query, kind):
    """Powarr media_llm.py. The per-library override affects rationale only."""
    service = LEAVES.get(kind, ("",))[0]
    model = profile["config"].get("explain_model", "")
    if model == "off":
        raise Review("KI-Begründungen sind in dieser Bibliothek ausgeschaltet")
    if task == "music.cleanup" and model:
        import ai22
        result = ai22.invoke(task, query, ctx, service=service, explanation_route=model)
        if not result.get("ok"):
            raise Review("Modell für die Bibliothek nicht verfügbar. Freigabe und Verbindung prüfen.")
        return result
    if service and "ai_scoped" in ctx:
        return ctx["ai_scoped"](task, query, service)
    return ctx["ai"](task, query)


def explain(db,ctx,p):
    saved=db.get(EXPLAIN,{})
    token=p.get('explain')
    if not 0<=time.time()-saved.get('at',0)<900 or token not in saved.get('rows',{}):
        raise Review('Seite bitte neu bewerten')
    item=json.loads(ctx['unseal'](saved['rows'][token]))
    profile=sections.summary(db,ctx,item)
    if (item['scope']!=scope(db,ctx) or item['policy']!=profile['revision'] or profile['changed']
            or item['id'] in sections.ignored(ctx,item['service'],item['kind'])):
        raise Review('Profil oder Schutzvorgaben geändert')
    require_window(ctx)
    task="music.cleanup"
    payload=dict(title=item['title'],count=item['watch'],
                 context="Erkläre die Bibliotheksbewertung kurz. Keine Handlungsfreigabe erteilen.",
                 evidence=f"{item['kind']} · {item['score']} von 100 Punkten · {item['size']} Bytes")
    answer=_explain_policy(ctx,profile,task,payload,item['kind'])
    return {"reason":care.safe(answer.get("reason")) if answer.get("ok") else "Keine KI-Antwort"}


def advice(db, ctx, item, p):
    profile=sections.summary(db,ctx,item)
    if (item['scope']!=scope(db,ctx) or item['policy']!=profile['revision'] or profile['changed']
            or profile["config"]["excluded"] or item['id'] in sections.ignored(ctx,item['service'],item['kind'])):
        raise Review('Profil oder Schutzvorgaben geändert')
    task = "music.second" if p.get("second") is True else "music.cleanup"
    require_window(ctx)
    query = {
            "title": item["title"],
            "count": item["watch"],
            "context": "Prüfe Gründe für die Aufbewahrung oder Entfernung einer Datei. Keine Löschfreigabe erteilen.",
            "evidence": "Prüfwert "
            + str(item["score"])
            + " von 100. Größe in Bytes "
            + str(item["proof"]["size"]),
        }
    answer=_explain_policy(ctx,profile,task,query,item['kind'])
    return {"reason": care.safe(answer.get("reason")) if answer.get("ok") else "Keine KI-Antwort"}


def review_pending(db,ctx):
    """Powarr's pending deletion review as one optional, non-authorizing job."""
    if not db.config["enabled"] or not ctx["media_allowed"]() or db.pending():
        return False
    queue=db.get(QUEUE,{})
    key=scope(db,ctx)
    if db.get(GRANT,{}).get("scope")==key:
        for entry in queue.values():
            if entry.get("review")!="Vorgemerkt" or entry.get("scope")!=key:continue
            # Record the attempt before sending. Never repeat an uncertain external request.
            entry["review"]="Ausgang unklar"
            db.put(QUEUE,queue)
            try:
                item=json.loads(ctx["unseal"](entry["payload"]))
                profile=sections.summary(db,ctx,item)
                if (not profile["config"]["pending_advice"] or profile["revision"]!=item.get("policy")
                    or profile["changed"] or item["scope"]!=key):
                    raise Review("Bereichsprofil geändert")
                fresh,_,_=inspect(db,ctx,item,entry["file"])
                if fresh["key"]!=entry["key"]:
                    raise Review("Datei geändert")
                result=advice(db,ctx,item,{})
                entry.update(review="KI-Hinweis",reason=ctx["seal"](result["reason"]))
            except (ValueError,TypeError,RuntimeError,KeyError,OSError,AttributeError,IndexError):
                entry["review"]="Keine aktuelle Bewertung"
            db.put(QUEUE,queue)
            db.put("pendingAdviceDue25",int(time.time())+60)
            return True
    db.put("pendingAdviceDue25",None)
    return False


def execute(db, ctx, p, entry, queue):
    now = int(time.time())
    if (
        entry["due"] > now
        or p.get("confirm") is not True
        or p.get("phrase") != PHRASE
        or not entry.get("review")
        or p.get("key") != entry.get("review")
        or not 0 <= now - entry.get("at", 0) <= 300
    ):
        raise Review("Aufschub, neue Vorschau und Bestätigung prüfen")
    snapshot = json.loads(ctx["unseal"](entry["payload"]))
    result, cfg, route = inspect(db, ctx, snapshot, entry["file"])
    if (
        entry["key"] != result["key"]
        or db.get(GRANT, {}).get("scope") != entry["scope"]
        or scope(db, ctx) != entry["scope"]
    ):
        raise Review("Schutzregeln, Freigabe oder Datei geändert")
    require_window(ctx)
    report = {
        "at": now,
        "title": entry["title"],
        "size": entry["size"],
        "scope": entry["scope"],
        "arr": entry["arr"],
        "status": "Unbestätigt",
        "receipt":secrets.token_hex(16),"parent":result["parent"],"parent_stamp":result["parent_stamp"],
        "file": entry["file"],
    }
    history = ([report] + db.get(LOG, []))[:500]
    with db.db:
        db.db.execute("BEGIN IMMEDIATE")
        del queue[p["id"]]
        db.put(QUEUE, queue)
        db.put(LOG, history)
    # Ambiguous delivery must never be resubmitted by an automatic retry.
    target = origin(cfg["url"]) + route
    headers = {"X-Api-Key": cfg["key"]}
    try:
        sent = request(target, {}, headers, method="DELETE", status_only=True)
        if sent in (200, 204) and request(target, {}, headers, status_only=True) == 404:
            report["status"] = "Bestätigt"
    except (ValueError, TypeError, OSError, RuntimeError):
        pass
    with db.db:
        db.db.execute('BEGIN IMMEDIATE')
        if report['status']=='Bestätigt':sections.account(db,report)
        db.put(LOG, history)
    return report


def handle(db, ctx, action, p):
    if action=='explain':
        return explain(db,ctx,p)
    current = state(db, ctx)
    if action.startswith("follow_"):return follow.handle(db,ctx,action[7:],p)
    if action == "state":
        return current
    if action == "grant":
        days = p.get("days", 7)
        if (
            p.get("revision") != current["revision"]
            or p.get("confirm") is not True
            or type(days) is not int
            or not 0 <= days <= 90
        ):
            raise Review("Zugriff oder Schonfrist prüfen")
        with db.db:
            db.db.execute("BEGIN IMMEDIATE")
            db.put(QUEUE, {})
            db.put(GRANT, {"days": days, "scope": scope(db, ctx)} if p.get("enabled") is True else {})
        return state(db, ctx)
    queue = db.get(QUEUE, {})
    if action in ("preview", "plan", "advice","link"):
        saved = db.get(PICK, {})
        if not 0 <= time.time() - saved.get("at", 0) < 900 or p.get("selection") not in saved.get("rows", {}):
            raise Review("Seite erneut bewerten")
        item = json.loads(ctx["unseal"](saved["rows"][p["selection"]]))
        if scope(db, ctx) != item["scope"]:
            raise Review("Profil geändert")
        if action == "advice":
            return advice(db, ctx, item, p)
        result, _, _ = inspect(db, ctx, item, positive(p["file"]))
        if action == "preview":
            db.put("disposal24Preview", {"key": result["key"], "at": time.time()})
            return result
        old = db.get("disposal24Preview", {})
        if action=='link':
            if (p.get('confirm') is not True or result['key']!=p.get('key') or old.get('key')!=result['key'] or
                not 0<=time.time()-old['at']<900):raise Review('Datei erneut prüfen')
            db.put(sections.link(db,item),result['id'])
            return {'file':result['id']}
        if (
            not current["enabled"]
            or p.get("confirm") is not True
            or result["key"] != p.get("key")
            or old.get("key") != p["key"]
            or not 0 <= time.time() - old["at"] < 900
            or len(queue) >= 50
        ):
            raise Review("Einzelfreigabe, Vorschau oder Warteschlange prüfen")
        key = digest([item["scope"], result["app"], result["id"]])
        if key in queue:
            raise Review("Datei bereits vorgemerkt")
        queue[key] = {
            "payload": seal(ctx, item),
            "file": result["id"],
            "scope": item["scope"],
            "key": result["key"],
            "title": item["title"],
            "size": result["size"],
            "arr": result["app"],
            "due": int(time.time()) + 86400 * current["days"],
        }
        if sections.summary(db,ctx,item)["config"]["pending_advice"]:
            queue[key]["review"]="Vorgemerkt"
            db.put("pendingAdviceDue25",0)
        db.put(QUEUE, queue)
        db.put("disposal24Preview", {})
        return state(db, ctx)
    if action == "restore":
        ids = p.get("ids")
        visible = {r["id"] for r in current["rows"]}
        if (p.get("revision") != current["revision"] or p.get("confirm") is not True or not current["enabled"]
            or not isinstance(ids,list) or not 1<=len(ids)<=50 or not all(isinstance(k,str) for k in ids)
            or len(set(ids))!=len(ids) or set(ids)-visible):
            raise Review("Aktuelle Vormerkungen auswählen und Wiederherstellung bestätigen")
        for key in ids:
            del queue[key]
        db.put(QUEUE,queue)
        return state(db,ctx)
    if p.get("revision") != current["revision"] or p.get("id") not in queue or not current["enabled"]:
        raise Review("Erneut laden oder Freigabe prüfen")
    entry = queue[p["id"]]
    if entry["scope"] != scope(db, ctx):
        raise Review("Profil geändert")
    if action == "cancel":
        del queue[p["id"]]
        db.put(QUEUE, queue)
        return state(db, ctx)
    if action == "check":
        result, _, _ = inspect(db, ctx, json.loads(ctx["unseal"](entry["payload"])), entry["file"])
        if result["key"] != entry["key"] or time.time() < entry["due"]:
            raise Review("Datei geändert oder Schonfrist noch aktiv")
        entry.update(review=secrets.token_hex(24), at=int(time.time()))
        db.put(QUEUE, queue)
        return dict(result, key=entry["review"], revision=state(db, ctx)["revision"])
    if action == "execute":
        report = execute(db, ctx, p, entry, queue)
        return dict(result=report["status"], **state(db, ctx))
    raise Review("Unbekannte Bereinigungsaktion")
