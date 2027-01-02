"""Configuration archive v2. Explicit allowlists, no bearer data or replay of grants."""
import hmac
import os
from pathlib import Path
import stat
from cryptography.fernet import InvalidToken
import json
import re
import secrets

import pgmodules31
from operations22 import dump

SYSTEM = ("backup25", "schedule", "arr23.config", "identity25", "media.api24",
          "lidarr29.config", "lidarr29.tuning", "book30.config", "management31",
          "problems68.policy", "ntfy35.config", "cardcal26.policy", "dav26.config",
          "tracking26.policy", "livetv26.approval")
MUSIC = ("config", "inputs", "clients", "options43", "discovery", "providers22", "transfer-settings",
         "imports23_options", "imports25.profile", "monitor45", "pipeline46", "library47.profile", "recognition52",
         "recovery50", "stalled50.hours", "care24.inboxes", "care24.logging", "care24.mapper",
         "care24.clients", "care25.connection", "care25.clients", "care25.beets", "care25.redis",
         "care24.profiles", "care.rules", "beets31.config", "music.wav53", "auto")
SERIES = ("config", "catalog57.state", "catalog57.links")
COVERAGE = (
    "Serverwartung (system/schedule), Berichte, Sicherung und Reparaturregeln",
    "Fortschrittsabgleich und Hörspielzeitplan (sync/maintenance-schedule.json) · nur Vergleich",
    "Medienordner, Verbindungsprofile und Podcastzuordnungen · nur Vergleich",
    "ntfy, Kategorien und Beobachter",
    "Private Aufgaben, DAV, Tracking und LiveTV",
    "Musik, Eingänge, Import, Erkennung und Bibliothekspflege",
    "Hörspiele, Katalogabgleich und Wachstumsschutz",
    "KI, Aufgabenprofile, Kosten und MCP",
    "Dienstverbindungen und Zugriffsregeln",
)
GUIDE = ("Zugänge und gebundene Freigaben werden nur verglichen. "
         "Am Ziel neu verbinden, prüfen und freigeben. "
         "Aufträge, Medien, Hörstände und Laufberichte sind kein Teil dieses Archivs.")
SKIP = {"revision", "rev", "generation", "history", "tested", "models", "found", "pending_oauth",
        "runs", "heartbeat", "checkedAt", "checked", "detailsUntil", "detailsViewed", "busy", "queued",
        "next", "last", "cursor", "preview", "deleteCount", "last_run", "last_seen", "last_check"}
CREDENTIAL = re.compile(
    r"(?i)(pass(word|wd)?|username|user|auth(entication)?|token|key(s)?|hash|secret(s)?|sealed|"
    r"credentials?|endpoint|url(s)?|uri|webhook|headers|cookie|origin|dsn|private|access|client_id|"
    r"source_url|apikey|api_key|refresh|oauth|verifier|seed|configfile|cert)")
BOUND = {"grant","grants","scope","signature","approval","permissions","allowed","allow",
         "identity","topology","reviewed","review","approved","gate_confirmed","sole_owner","seal",
         "auto","automatic","auto_purge","edit","write","delete","external","internal","direct_consent",
         "action_consent","consent","delegation","minimumLinks","minimumMaps","actions","trusted","loopback32","automatic31","sub","proxies","only",
         "header","direct_channels","role","permitted","privileges","delete_limit","add_artist"}
ONLY = {
    "cardcal26.policy": ("interval","deleteLimit","enabled","automatic","signature","approval","topology",
                         "minimumLinks","minimumMaps"),
    "tracking26.policy": ("enabled","signature","identity","minimum"),
    "dav26.config": ("accounts","pairs"),
    "livetv26.approval": ("enabled","source","selected","cache","stale","timeout"),
    "ntfy35.config": ("config",),
    "catalog57.state": ("config",),
    "recovery50": ("settings",),
    "monitor45": ("profiles","scope"),
    "pipeline46": ("options","scope"),
    "library47.profile": ("options","scope"),
}

def records(ops, readonly):
    with ops.transaction(False) as con:
        for name in SYSTEM:
            data = ops.get(name, None, con)
            if data is not None:
                yield "system", name, data
    for module, sql, args in (
        ("ai22", "SELECT name,data FROM config WHERE name IN ('budget46','mcp','discard24') "
                 "OR name LIKE 'task:%' OR name LIKE 'profile:%' OR name LIKE 'area:%'", ()),
        ("music", "SELECT k,v FROM meta WHERE k IN ("+",".join("?" for _ in MUSIC)+") "
                  "OR k LIKE '%.config' OR k LIKE '%.profiles' OR k LIKE '%.rules' "
                  "OR k LIKE 'reviewPolicies25:%'", MUSIC),
        ("series22", "SELECT key,value FROM meta WHERE key IN (?,?,?)", SERIES),
        ("care22", "SELECT service,payload FROM profiles", ()),
    ):
        path = ops.root / (module + ".sqlite")
        if pgmodules31.present(path):
            with readonly(path) as con:
                clients = None
                for name, value in con.execute(sql, args):
                    if module == "care22":
                        yield module, name, {"sealed":value}
                    elif value is not None:
                        data = json.loads(value)
                        if module == "music" and name == "clients":
                            clients = data
                        yield module, name, data
                if module == "series22":
                    from catalog_links57 import LABELS
                    for client in sorted(LABELS):
                        field = "catalog57.trust." + client
                        found = con.execute("SELECT value FROM meta WHERE key=?", (field,)).fetchone()
                        trust = json.loads(found[0]) if found and found[0] else None
                        if trust:
                            # Only the salted comparison fingerprint is archived.
                            yield module, field, {"approval": [trust["scope"], trust.get("approval72")
                                or sorted(trust["known"])]}
                if isinstance(clients, dict) and clients:
                    # Only the current profile per connection. Never archive its
                    # old credential scopes, test/live counters or pending files.
                    from music_audio import digest as music_digest
                    profiles = {}
                    for alias, cfg in clients.items():
                        key = "care25.clients." + music_digest([alias,cfg])
                        row = con.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
                        if row and row[0] is not None:
                            profiles[alias] = json.loads(row[0])
                    if profiles:
                        yield module, "care25.client_profiles", profiles


def state71(ops):
    root = Path(os.environ.get("BA22_STATE") or ops.root.parent)
    if root.is_symlink():
        raise ValueError("Zustandspfad prüfen.")
    return root


def controls71(ops):
    """The worker and web mounts normally refer to the same control directory."""
    seen = set()
    for prefix, root in (("control",state71(ops)), ("admin-web/control",os.getenv("ADMIN_STATE_DIR"))):
        if not root:
            continue
        path = Path(root) / "control"
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Verwaltungspfad prüfen.")
        try:
            st = path.stat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError("Verwaltungspfad prüfen.")
        identity = (st.st_dev,st.st_ino)
        if identity not in seen:
            seen.add(identity)
            yield prefix,path


def _fixed71(path):
    try:
        fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,"rb") as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or not 0<st.st_size<=32*1024**2:
            raise ValueError("Einstellungsdatei prüfen.")
        buf = f.read(st.st_size+1)
        if len(buf)!=st.st_size or os.fstat(fd).st_ctime_ns!=st.st_ctime_ns:
            raise ValueError("Einstellungen wurden während der Sicherung geändert.")
        return buf


def _external71(ops, readonly, result, key):
    """All external values are opaque, salted comparisons, never replayable exports."""
    def mark(group, name, obj):
        result[group][name] = hmac.new(key,dump([group,name,obj]),"sha256").hexdigest()

    def sealed(raw):
        # A separate key can be in use for an older worker. In that case even
        # a re-encryption is a change to the opaque source, never an omitted row.
        try:
            return ops.decode(raw)
        except InvalidToken:
            return {"opaque":hmac.new(key,raw,"sha256").hexdigest()}

    buf = _fixed71(state71(ops)/"maintenance-schedule.json")
    if buf is not None:
        schedule = json.loads(buf)
        if not isinstance(schedule,dict) or not isinstance(schedule.get("overrides"),dict):
            raise ValueError("Zeitplan des Fortschrittsabgleichs prüfen.")
        mark("settings","sync/maintenance-schedule.json",
             [schedule.get("interval_seconds"),schedule["overrides"]])
    for prefix,base in controls71(ops):
        buf = _fixed71(base/"folders.json")
        if buf is not None:
            folders = json.loads(buf)
            if isinstance(folders,dict):
                folders.pop("revision",None)
            mark("approvals",prefix+"/folders.json",folders)
        buf = _fixed71(base/"connections.enc")
        if buf is not None:
            profiles = sealed(buf)
            if isinstance(profiles,dict):
                profiles.pop("revision",None)
            mark("connections",prefix+"/connections.enc",profiles)
        path = base/"admin.sqlite"
        if path.is_symlink():
            raise ValueError("Verwaltungsdatenbank prüfen.")
        if not path.is_file():
            continue
        with readonly(path) as db:
            rows = db.execute("SELECT key,value FROM settings WHERE key GLOB 'podcast27.*' ORDER BY key")
            other = []
            for name,value in rows:
                raw = value.encode("utf-8") if isinstance(value,str) else value
                data = sealed(raw)
                if name in ("podcast27.rpodder","podcast27.minuspod"):
                    if isinstance(data,dict) and "opaque" not in data:
                        # Exclude polling, playback and other per-run state.
                        data = {field:data[field] for field in ("url","secret","interval","username","proxy_base",
                                    "enabled","bidirectional") if field in data}
                    mark("connections",prefix+"/admin.sqlite/"+name,data)
                elif name=="podcast27.routes":
                    mark("approvals",prefix+"/admin.sqlite/"+name,data)
                else:
                    other.append([name,data])
            if other:
                mark("approvals",prefix+"/admin.sqlite/podcast27.*",other)


def _inputs73(profiles):
    # Same stable fields as music_batch.profile_revision, including in older archives.
    return {alias: ({k:v for k,v in entry.items() if k not in ("at","error","count")}
                    if isinstance(entry, dict) else entry) for alias,entry in profiles.items()}


def snapshot(ops, readonly, salt=None):
    """The random comparison key lives only inside the encrypted archive."""
    salt = salt or secrets.token_hex(32)
    key = bytes.fromhex(salt)
    result = dict(version=2, salt=salt, settings={}, connections={}, approvals={},
                  coverage=list(COVERAGE), guide=GUIDE)
    _external71(ops,readonly,result,key)
    for module, name, data in records(ops, readonly):
        full = module + "/" + name
        private = {"connections": [], "approvals": []}
        if name in ONLY and isinstance(data, dict):
            data = {k:v for k,v in data.items() if k in ONLY[name]}
        if full == "music/inputs":
            data = _inputs73(data)

        def project(value, path=()):
            if isinstance(value, list):
                return [project(v, path+(i,)) for i,v in enumerate(value)]
            if not isinstance(value, dict):
                if isinstance(value,str) and ("://" in value or value.startswith(("sk-","Bearer ","ntfy_","gAAAA"))):
                    private["connections"].append((path,value))
                    return None
                return value
            out = {}
            for field,v in sorted(value.items()):
                loc = path+(field,)
                low = field.lower()
                if field in SKIP:
                    continue
                if (CREDENTIAL.fullmatch(low) or low.endswith(("_password","_key","_secret","_token","_url","_sealed"))
                        or low in ("apitoken","accesstoken","refreshtoken","clientsecret","clientid","basic")
                        or (name=="livetv26.approval" and field=="source")
                        or (name=="schedule" and field=="options" and "channels" in path)
                        or (name=="dav26.config" and field in ("oauth","pending","access_token"))
                        or (name=="mcp" and field=="accounts")):
                    private["connections"].append((loc,v))
                elif (field in BOUND or low.startswith(("allow_","can_","auto_")) or
                      (name in ("care25.client_profiles","care24.clients") and field in
                       ("dry","purge","expire","orphans","failed","move","retry","unlink_mode","cleaner_seed"))
                      or field in ("mode","schedule") or (name=="problems68.policy" and field in
                      ("ai","night","catalog","library","server","media")) or
                      field=="enabled" and full!="music/config"):
                    private["approvals"].append((loc,v))
                else:
                    out[field] = project(v,loc)
            return out

        if full == "music/imports25.profile":
            # Only numeric limits and verbosity are portable. Keep approvals
            # (including sharing names with AI) and endpoint bindings opaque.
            limits = {"interval","workers","limit","pause","depth","retention","age","leftover",
                      "settle","nzb_age","low_score","skip_source","missing_age","log"}
            connections = {"watch","handoff","blackhole","failed","trash","soularr","soul_remote",
                           "soul_local","clients","dashboard","links","journal"}
            fields = data["values"]
            value = {"values":project({k:v for k,v in fields.items() if k in limits})}
            private["approvals"].append(("scope", data.get("scope")))
            for field,v in sorted(fields.items()):
                if field not in limits:
                    private["connections" if field in connections else "approvals"].append((field,v))
        elif name in ("media.api24","management31"):
            private["connections"].append((name,data))
            value = {}
        elif name in ("music.wav53","auto","pipeline46.rules","arr24.delegation"):
            private["approvals"].append((name,data))
            value = {}
        else:
            value = project(data)
        result["settings"][full] = value
        for group, values in private.items():
            if values:
                result[group][full] = hmac.new(key,dump([full,group,values]),"sha256").hexdigest()
    return result


def compare(ops, readonly, doc):
    if (doc.get("version") not in (1,2) or not isinstance(doc.get("settings"),dict)):
        raise ValueError("Unbekanntes Konfigurationsarchiv.")
    legacy = doc["version"] == 1
    if not legacy and (not isinstance(doc.get("salt"),str) or not re.fullmatch("[0-9a-f]{64}",doc["salt"])):
        raise ValueError("Vergleichsschlüssel fehlt.")
    live = snapshot(ops,readonly,None if legacy else doc["salt"])
    def changes(group):
        old = live[group]
        new = doc.get(group, {})
        def change(k):
            if k not in new:
                return "nur im laufenden System"
            if k not in old:
                return "neu"
            if legacy and k in (live["connections"].keys() | live["approvals"].keys()):
                return "altes Format · eingeschränkt vergleichbar"
            if group=="settings" and k=="music/inputs":
                return "unverändert" if old[k]==_inputs73(new[k]) else "geändert"
            return "unverändert" if old[k]==new[k] else "geändert"
        return [dict(name=k,state=change(k)) for k in sorted(old.keys() | new.keys())]
    return dict(diff=changes("settings"), connections=[] if legacy else changes("connections"),
                approvals=[] if legacy else changes("approvals"), legacy=legacy,
                coverage=doc.get("coverage",[]), guide=GUIDE)
