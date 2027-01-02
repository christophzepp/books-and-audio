"""Read-only service suggestions. No resolver, port probing or credential reuse.

The only live request is an explicit status call to the existing Unix host
bridge. Inventory names, addresses and inferred ports are hints, not authority
to test a connection or move credentials. Never return path, query or userinfo.
"""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import partial
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import time
from urllib.parse import urlsplit

import inventory25
import inventory31
from connection_manager import validate_url
from operations22 import digest

LIMIT = 300
HOST_TTL = 300
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,126}")
_ID = re.compile(r"[\w. /:-]{1,140}")
# A missing port deliberately produces a review-only entry. Do not invent a
# network endpoint for a host-only job, database or unidentified application.
PORTS = dict(inventory25.CATALOG.values())
PORTS.update(
    audiobookshelf=80, bookorbit=3000, bookbridge=None, pinepods=8040, rpodder=3005,
    minuspod=8000, ntfy=80, gotify=80, apprise=8000, nextcloud=80, opentodo=None,
    vikunja=3456, caldav=None, carddav=None, radicale=5232, baikal=80,
    livetv=8080, listenarr=4545, readarr=8787, chaptarr=8789, bookshelf=None,
    readmeabook=None, tidarr=8484, tautulli=8181, subsonic=None, qdrant=6333,
    slskd=5030, invidious=3000, dabmusic=None, lucida=None, triple=None, soularr=None,
    rtorrent=None, amule=None, utorrent=None,
    musicbrainz=5000, ollama=11434, lmstudio=1234, localai=8080, vllm=8000,
    tubearchivist=8000, tdarr=8265, neutarr=None, sportarr=None, autopulse=None,
    dockge=5001, drydock=None, kopia=None, snapraid=None, postgres=None,
    immich=2283, hibiscus=None, homeassistant=8123, homey=None,
)
LABELS = {
    "audiobookshelf": "Audiobookshelf", "bookorbit": "BookOrbit", "bookbridge": "BookBridge",
    "pinepods": "PinePods", "rpodder": "rPodder", "minuspod": "MinusPod", "ntfy": "ntfy",
    "ntfy35": "ntfy", "nextcloud": "Nextcloud", "opentodo": "OpenTodo", "caldav": "CalDAV",
    "carddav": "CardDAV", "icloud": "iCloud", "livetv": "LiveTV-HD", "readmeabook": "ReadMeABook",
    "subsonic": "OpenSubsonic", "musicbrainz": "MusicBrainz", "slskd": "slskd",
    "lmstudio": "LM Studio", "localai": "LocalAI", "vllm": "vLLM", "tubearchivist": "Tube Archivist",
    "neutarr": "NeutArr", "tdarr": "Tdarr", "snapraid": "SnapRAID", "postgres": "PostgreSQL",
    "homeassistant": "Home Assistant", "sabnzbd": "SABnzbd", "qbittorrent": "qBittorrent",
    "nzbget": "NZBGet", "telegram": "Telegram", "email": "E-Mail", "webhook": "Webhook",
    "https": "HTTPS-Prüfung", "http": "HTTP-Prüfung", "unknown": "Unklare Zuordnung",
    "lastfm": "Last.fm", "youtube": "YouTube", "listenbrainz": "ListenBrainz",
    "soundcloud": "SoundCloud", "dabmusic": "DAB Music", "triple": "TripleTriple",
}
ALIASES = {name: pair[0] for name, pair in inventory25.CATALOG.items()}
ALIASES.update({key: key for key in PORTS})
ALIASES.update(abs="audiobookshelf", postgresql="postgres", navidrome="subsonic",
               opensubsonic="subsonic", readmeabook="readmeabook",
               hibiscusserver="hibiscus", livetvhd="livetv")
# Native clients and operational evidence are intentionally distinct.
OBSERVE_ONLY = {"dockge", "drydock", "kopia", "snapraid", "postgres", "livetv", "immich",
                "hibiscus", "homeassistant", "homey", "tdarr", "neutarr", "sportarr",
                "tubearchivist", "autopulse", "opentodo", "vikunja"}
ENV_ORIGINS = {
    "LISTENARR_ORIGIN": "listenarr", "SERIES_READARR_ORIGIN": "readarr",
    "SERIES_BOOKSHELF_ORIGIN": "bookshelf", "SERIES_CHAPTARR_ORIGIN": "chaptarr",
    "SERIES_RMAB_ORIGIN": "readmeabook", "SERIES_ABS_ORIGIN": "audiobookshelf",
    "SERIES_JELLYFIN_ORIGIN": "jellyfin",
}
MESSAGES = {
    "new": "Vorschlag. Adresse, Port und Dienst vor der Übernahme prüfen.",
    "configured": "Profil vorhanden. Die Erreichbarkeit wurde hier nicht geprüft.",
    "changed": "Andere Adresse oder weitere Instanz. Vorhandenes Profil vergleichen.",
    "other_network": "Anderes Netz als im gespeicherten Profil. Netzwerkzuordnung prüfen.",
    "duplicate": "Mehrfacher Eintrag. Zuordnung und gewünschte Instanz prüfen.",
    "conflict": "Widersprüchliche Zuordnung. Dienst und Quelle prüfen.",
    "incomplete": "Nur Inventarhinweis. Zugang und Dienst im zuständigen Bereich prüfen.",
}


def _address(value):
    """Project only a valid HTTP(S) origin. Never resolve a name here."""
    if not isinstance(value, str) or not 1 <= len(value) <= 2048 or re.search(r"[\s\\\x00-\x1f]", value):
        return ""
    try:
        url = urlsplit(value)
        host = (url.hostname or "").rstrip(".")
        if not host or url.scheme not in ("http", "https") or url.username is not None or url.port == 0:
            return ""
        if url.netloc.endswith(":") or "%" in host:
            return ""
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if ip.is_link_local or ip.is_unspecified or ip.is_multicast or getattr(ip, "ipv4_mapped", None):
                return ""
            host = f"[{ip}]" if ip.version == 6 else str(ip)
        port = url.port
        suffix = "" if port in (None, 443 if url.scheme == "https" else 80) else f":{port}"
        return validate_url(f"{url.scheme}://{host}{suffix}", resolve=False)
    except ValueError:
        return ""


def _target(value):
    """Local identity only. Distinguish reverse-proxy base paths without exporting them."""
    origin = _address(value)
    if not origin:
        return ""
    parsed = urlsplit(value)
    if parsed.query or parsed.fragment:
        return ""
    return digest([origin, parsed.path.rstrip("/")])


def _overlap(paths):
    """Compare path components only within the same namespace. Never touch the filesystem."""
    seen = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw.startswith("/") or raw.startswith("//"):
            continue
        path = PurePosixPath(raw)
        if path == PurePosixPath("/") or ".." in path.parts:
            continue
        if path in seen or any(path in other.parents or other in path.parents for other in seen):
            return True
        seen.add(path)
    return False


def _names(names):
    result = set()
    for name in names:
        parts = re.split("[._-]+", name)
        for width in (1, 2, 3):
            for i in range(len(parts) - width + 1):
                key = "".join(parts[i:i+width])
                if key in ALIASES:
                    result.add(ALIASES[key])
    return result


def _labels(raw):
    return {s.lower() for s in raw if isinstance(s, str) and _NAME.fullmatch(s.lower())}


def _network(ip):
    # Only use a known CIDR. No guessed /24 or inference from a hostname.
    return next((n for n in inventory25.NETWORKS if ip.version == n.version and ip in n), None)


@dataclass
class Entry:
    kind: str
    url: str
    source: str
    profile: str = ""
    aliases: tuple = ()
    networks: tuple = ()
    conflict: bool = False
    incomplete: bool = False
    hidden: bool = False
    inferred: bool = False
    target: str = ""


class Inventory:
    def __init__(self):
        self.items = []
        self.sources = {}
        self.issues = []
        self.edges = []
        self.rules = {}
        self.truncated = False
        self.labels = dict(LABELS)

    def collect(self, key, label, reader):
        start = len(self.items)
        before = len(self.issues)
        edges = len(self.edges)
        previous = self.rules
        self.source = key
        try:
            examined = reader()
            status = "ok" if examined or len(self.items) > start or len(self.issues) > before or len(self.edges) > edges else "empty"
        except Exception:
            # One inaccessible file/database must neither hide other sources nor
            # publish a partially parsed source. Remote/OS error text is private.
            del self.items[start:]
            del self.issues[before:]
            del self.edges[edges:]
            self.rules = previous
            status = "unavailable"
        self.sources[key] = dict(id=key, label=label, status=status, count=len(self.items)-start)

    def profile(self, kind, value, ident, *, hidden=False):
        if not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", kind):
            return
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            return
        address = _address(value)
        if address or hidden:
            self.items.append(Entry(kind, address, self.source, profile=ident, hidden=hidden,
                                    target=_target(value)))

    def warn(self, kind, message):
        issue = dict(kind=kind, message=message)
        if issue not in self.issues:
            self.issues.append(issue)

    def observe(self, name, address=None, *, aliases=(), port=None, tls=False, networks=(),
                kind=None, stale=False, image=""):
        if not isinstance(name, str) or not _NAME.fullmatch(name.lower()) or type(tls) is not bool:
            return
        name = name.lower()
        names = _labels(aliases if self.source == "directory" else [name, *aliases])
        if port is not None and (type(port) is not int or not 1 <= port <= 65535):
            return
        if address is not None:
            if not isinstance(address, str) or "%" in address:
                return
            ip = ipaddress.ip_interface(address).ip
            if not _network(ip) or not any(ip in n and (ip.version == 6 or n.prefixlen >= 31 or
                    ip not in (n.network_address, n.broadcast_address)) for n in networks):
                return
            host = f"[{ip}]" if ip.version == 6 else str(ip)
        else:
            host = name
        rule = self.rules.get(name, {}) if self.source != "directory" else {}
        target = rule.get("target", "")
        if target == "ignore":
            return
        assigned = target.startswith("profile:")
        if assigned:
            previous = next((p for p in self.items if p.profile == target[8:] and p.url), None)
            if previous is None:
                self.items.append(Entry("unknown", "", self.source, aliases=(name,), conflict=True))
                return
            ref = urlsplit(previous.url)
            kind = previous.kind
            tls = ref.scheme == "https"
            port = ref.port or (443 if tls else 80)
        elif target:
            kind, port, tls = target, rule.get("port") or port, rule["tls"]
        choices = {kind} if kind else _names(names | _labels([image]))
        if not choices:
            # A renamed service can still be identified by a configured host
            # and port. Never turn arbitrary labels into a new service.
            matches = set()
            for item in self.items:
                if not item.profile or item.hidden or not item.url or item.kind not in PORTS:
                    continue
                known = urlsplit(item.url)
                known_port = known.port or (443 if known.scheme == "https" else 80)
                if known.hostname in names and (port is None or known_port == port):
                    matches.add((item.kind, known_port, known.scheme == "https"))
            if len(matches) != 1:
                return
            kind, port, tls = matches.pop()
            choices = {kind}
        conflict = len(choices) > 1
        kind = "unknown" if conflict else next(iter(choices))
        if not conflict and kind not in PORTS:
            return
        projected = port or PORTS.get(kind)
        endpoint = _address(f"{'https' if tls else 'http'}://{host}:{projected}") if projected else ""
        self.items.append(Entry(kind, endpoint, self.source, aliases=tuple(sorted(names)),
                                networks=tuple(networks), conflict=conflict,
                                incomplete=stale or not endpoint or kind in OBSERVE_ONLY,
                                inferred=port is None))

    def core(self, store):
        for profile in store.list_connections().get("profiles", [])[:100]:
            self.profile(profile["kind"], profile["settings"].get("url"), profile["id"])

    def folders(self, store):
        if not hasattr(store, "list_folders"):
            return
        rows = store.list_folders()
        if rows.get("unavailable"):
            raise ValueError
        active = [r["paths"] for r in rows.get("rows", []) if r.get("active") is True]
        for side in ("server", "worker", "abs", "bo", "jf", "bb"):
            if _overlap(r.get(side) for r in active):
                self.warn("folders", "Aktive Ordnerzuordnungen überschneiden sich. "
                          "Die Importordner in der Ordnerverwaltung vergleichen.")
                break
        return len(active)

    def podcasts(self, store):
        import podcast27
        for kind in podcast27.PROVIDERS:
            self.profile(kind, podcast27._get(store, "podcast27."+kind).get("url"), "podcast27:"+kind)
        profile = podcast27._get(store, "minusabs74").get("profile") or {}
        self.profile("minuspod", profile.get("url"), "minusabs74:profile")

    def media(self, ops):
        import arr23
        for ident, item in arr23._instances(ops.get(arr23.CONFIG, {}).get("services", {})):
            self.profile(ident.split("/")[0], item["url"], ident)
        cfg = ops.get("lidarr29.config", {}).get("config", {})
        for field, kind in (("lidarr_url", "lidarr"), ("tidarr_url", "tidarr"), ("sab_url", "sabnzbd")):
            self.profile(kind, cfg.get(field), "lidarr29:"+kind)

    def books(self, ops):
        profiles = ops.get("book30.config", {}).get("profiles", {})
        seen = set()
        for row in profiles.values():
            if row.get("enabled") is not True:
                continue
            for kind, field in (("tidarr", "category"), ("sabnzbd", "sab_category")):
                if not row.get(field) or (kind == "sabnzbd" and row.get("sab_enabled") is not True):
                    continue
                key = (kind, row[field].casefold())
                if key in seen:
                    self.warn(kind, "Mehrere aktive Buchquellen verwenden dieselbe Downloadkategorie. "
                              "Kategorie und Importzuständigkeit prüfen.")
                seen.add(key)
        return len(seen)

    def music(self, data):
        from music_clients import CLIENTS, TORRENT
        cfg = data.get("config", {})
        self.profile("lidarr", cfg.get("url"), "music22:lidarr")
        self.profile("sabnzbd", cfg.get("sab_url"), "music22:sabnzbd")
        for kind, item in data.get("discovery", {}).items():
            self.profile(kind, item.get("url"), "discovery:"+kind)
        for slot, item in data.get("care24.profiles", {}).items():
            self.profile(item["service"], item.get("url"), "care24:"+digest(slot)[:16])

        clients = data.get("clients", {})
        targets, rules = set(), {}
        for name, row in clients.items():
            kind = row.get("kind")
            endpoint = _target(row.get("url"))
            if kind not in CLIENTS or not endpoint:
                continue
            self.profile(kind, row["url"], "client:"+digest(name)[:16])
            if (kind, endpoint) in targets:
                self.warn(kind, "Mehrere Downloadprofile verwenden dieselbe Client-Adresse. "
                          "Konto und Kategorie vor einer Zusammenführung prüfen.")
            targets.add((kind, endpoint))
            # Separate categories and accounts can legitimately use distinct seeding limits.
            if kind in TORRENT and "seed_ratio" in row and "seed_hours" in row:
                key = (kind, endpoint, row.get("user"), row.get("category"))
                limits = (row["seed_ratio"], row["seed_hours"])
                if key in rules and rules[key] != limits:
                    self.warn(kind, "Für denselben Client, dasselbe Konto und dieselbe Kategorie "
                              "sind unterschiedliche Seedziele gespeichert.")
                rules[key] = limits
        if cfg.get("enabled") is not True:
            return
        source = cfg.get("source")
        if source and (source not in clients or cfg.get("category") != clients[source].get("category")
                       or cfg.get("client") != source):
            self.warn("lidarr", "Die gewählte Downloadquelle passt nicht zu Client oder "
                      "Kategorie im Lidarr-Importprofil.")
        active = [p for p in data.get("inputs", {}).values() if p.get("enabled") is True]
        for row in active:
            if row.get("kind") == "client" and (row.get("client") == cfg.get("client")
                    or row.get("client") not in clients
                    or row.get("category") != clients[row["client"]].get("category")):
                self.warn("lidarr", "Zusätzlicher Musikeingang und Downloadprofil widersprechen sich. "
                          "Clientzuordnung und Kategorie vergleichen.")
        # A SAB monitor observes the inbox root by design. It does not own every subfolder.
        active.extend(p for p in data.get("monitor45", {}).get("profiles", [])
                      if p.get("enabled") is True and p.get("kind") != "sab")
        if _overlap(p.get("folder") for p in active):
            self.warn("lidarr", "Aktive Musikeingänge verwenden gleiche oder verschachtelte "
                      "Importordner. Ordner und automatische Überwachung vergleichen.")

    def modules(self, ops, module):
        import pgmodules31
        path = Path(ops.root) / (module+".sqlite")
        if path.is_symlink() or path.parent.is_symlink() or not pgmodules31.present(path):
            return
        with closing(pgmodules31.open_db(path, read=True, timeout=1)) as db:
            if module == "ai22":
                import ai22
                for ident, item in ai22._profiles(db).items():
                    provider = item.get("provider")
                    if provider in ai22.providers.PRESETS:
                        kind = re.sub("[^a-z0-9]", "", provider.lower())
                        if provider == "Eigener Endpunkt":
                            kind = "compatible"
                        self.labels[kind] = provider
                        self.profile(kind, item.get("url"), "ai22:"+ident)
            elif module == "care22":
                for kind, blob in db.execute("SELECT service,payload FROM profiles"):
                    item = json.loads(ops.decode(blob.encode("ascii")))
                    self.profile(kind, item.get("url"), "care22:"+kind)
            elif module == "series22":
                import series22
                import catalog57
                saved = series22.get(db, catalog57.STATE, {})
                cfg = saved.get("config", {})
                leader = cfg.get("leader")
                for target in cfg.get("targets", []):
                    if leader in catalog57.LABELS and target in catalog57.LINKABLE and leader != target:
                        checked = [saved.get("views", {}).get(k, {}) for k in (leader, target)]
                        self.edges.append(dict(left=leader, right=target, mode="catalog",
                                               ready=all(v.get("baseline") is not None
                                                         and not v.get("issue") for v in checked)))
                for kind, blob in series22.get(db, "catalog57.links", {}).items():
                    self.profile(kind, ops.decode(blob.encode("ascii")).get("url"), "catalog57:"+kind)
            elif module == "music":
                rows = db.execute("SELECT k,v FROM meta WHERE k IN "
                                  "('config','discovery','clients','inputs','monitor45','care24.profiles')")
                self.music({key: json.loads(raw) for key, raw in rows})

    def dav(self, ops):
        cfg = ops.get("dav26.config", {})
        accounts = cfg.get("accounts", {})
        for ident, item in accounts.items():
            kind = item["kind"]
            if kind in ("icloud", "google"):
                self.profile(kind, "", "dav26:"+ident, hidden=True)
            elif kind == "caldav":
                for key, service in (("cal_url", "caldav"), ("card_url", "carddav")):
                    if item.get(key):
                        host = urlsplit(item[key]).hostname or ""
                        if "nextcloud" in _names([host]) or "/remote.php/" in item[key]:
                            service = "nextcloud"
                        self.profile(service, item[key], "dav26:"+ident, hidden=True)
        writes = {}
        for ident, pair in cfg.get("pairs", {}).items():
            if pair.get("schedule") not in ("sync", "append") or not pair.get("reviewed"):
                continue
            service = pair["service"]
            # Labels, collection names, paths and logins are private. Only project
            # protocol, direction and service kind into the connection overview.
            types = {"caldav": "DAV", "icloud": "iCloud", "google": "Google"}
            a, b = [types.get(accounts.get(pair[k], {}).get("kind"), "DAV") for k in ("a", "b")]
            directions = set()
            for _, ca, cb, direction, _ in pair["collections"]:
                if direction in ("a_to_b", "b_to_a", "both") and direction not in directions:
                    directions.add(direction)
                    source, target = (b+" B", a+" A") if direction=="b_to_a" else (a+" A", b+" B")
                    mode = {"calendar":"calendar", "contacts":"contacts","tasks":"tasks"}.get(service, "dav")
                    self.edges.append(dict(left=source, right=target, mode=mode, both=direction=="both",
                                           ready=all(pair[k] in accounts for k in ("a","b"))))
                for side, collection in (("a", ca), ("b", cb)):
                    if direction not in ("both", "b_to_a" if side == "a" else "a_to_b"):
                        continue
                    account = pair[side]
                    found = accounts.get(account, {}).get("found", {}).get(service, {})
                    destination = _target(found.get(collection, {}).get("url"))
                    key = (service, destination or (account, collection))
                    if key in writes and writes[key] != ident:
                        self.warn("dav", "Mehrere DAV-Zeitpläne schreiben in dieselbe Sammlung. "
                                  "Richtungen und Zeitpläne der Paare prüfen.")
                    writes[key] = ident

    def reports(self, ops):
        import notify24
        reports = ops.get("schedule", {}).get("reports", {})
        for row in reports.get("channels", []):
            kind = row["kind"]
            if kind in notify24.FIELDS:
                self.labels[kind] = notify24.FIELDS[kind][0]
                self.profile(kind, row.get("endpoint"), "notify24:"+row["id"], hidden=True)

    def ntfy(self, ops):
        cfg = ops.get("ntfy35.config", {}).get("config", {})
        self.profile("ntfy", cfg.get("url"), "ntfy35:server")
        for watch in cfg.get("watches", []):
            if watch["kind"] == "https":
                self.profile("https", watch.get("target"), "ntfy35:"+watch["id"], hidden=True)

    def docker_watches(self, ops, now):
        import ntfy35
        cfg = ops.get(ntfy35.CONFIG, {}).get("config", {})
        for watch in cfg.get("watches", []):
            if watch["kind"] != "docker" or not ntfy35.active(cfg, watch):
                continue
            snapshot = ops.get("ntfy35.images."+watch["id"], {})
            if not snapshot:
                continue
            stale = not 0 <= now-snapshot["at"] <= max(180, 120 * watch["minutes"])
            images = {r["name"]: r["target"].split("/")[-1] for r in snapshot.get("rows", [])}
            for name, state in list(snapshot.get("containers", {}).items())[:1000]:
                self.observe(name, image=images.get(name, ""), stale=stale or state != "running")

    def environment(self):
        for key, kind in ENV_ORIGINS.items():
            value = os.getenv(key)
            if value:
                self.profile(kind, value, "series22:"+kind)
        checks = json.loads(os.getenv("BA_SERVER67_CHECKS", "{}"))
        for index, value in enumerate(list(checks.values())[:12]):
            origin = _address(value)
            if origin:
                self.profile(urlsplit(origin).scheme, origin, "server67:"+str(index), hidden=True)

    def passive(self, cfg, now):
        if not cfg.get("source"):
            return
        nets = inventory31._networks(cfg["networks"])
        rules = {r["name"]: r for r in cfg.get("rules", [])}
        rows, _ = inventory31._records(cfg.get("records", []), nets)
        self.rules = rules
        interval = cfg.get("interval", 0)
        stale = bool(cfg.get("failure") or
                     (interval and not 0 <= now-cfg.get("checked", 0) <= max(180, 2 * interval)))
        for row in rows:
            self.observe(**row, networks=nets, stale=stale)

    def mounted(self, source, nets):
        if source == "docker":
            rows, _ = inventory31._mount(nets)
            for row in rows:
                self.observe(**row, networks=nets)
        else:
            for index, (name, address, port, tls) in enumerate(inventory31._source("dnssd")):
                if index >= 1000:
                    raise ValueError
                self.observe(name.lstrip("_"), address, port=port, tls=tls, networks=nets)

    def directory(self, cfg, now):
        if not cfg.get("enabled"):
            return
        if not isinstance(cfg.get("sources"), list):
            raise ValueError
        net = inventory31._net(cfg["network"])
        stale = not 0 <= now-cfg.get("checked", 0) <= max(180, 2*cfg.get("interval", 900))
        for row in cfg.get("candidates", [])[:1000]:
            kind = row["kind"]
            origin = _address(row.get("url"))
            if not origin or kind not in PORTS:
                continue
            url = urlsplit(origin)
            aliases = _labels(row.get("aliases", []))
            if any(self.rules.get(a, {}).get("target") == "ignore" for a in aliases):
                continue
            self.observe(kind, url.hostname, aliases=aliases, kind=kind, networks=(net,),
                         port=url.port or (443 if url.scheme == "https" else 80),
                         tls=url.scheme == "https", stale=stale)

    def host(self, store, now, refresh):
        # Keep a bounded, transient projection per server. Never cache host logs,
        # container metadata, arbitrary labels or a failed refresh as a success.
        cache = getattr(store, "_discovery74_host", None)
        if refresh:
            import maintenance22
            store._discovery74_host = None
            raw = maintenance22.host({"op": "status"}).get("containers")
            if not isinstance(raw, list):
                raise ValueError
            names = _labels(s.split("/")[-1] for s in raw[:1000] if isinstance(s, str)
                            and re.fullmatch(r"(?:[\w.-]+/)?[\w.-]+", s))
            cache = (now, sorted(name for name in names if _names([name]) or name in self.rules))
            store._discovery74_host = cache
        if cache and 0 <= now-cache[0] <= HOST_TTL:
            for name in cache[1]:
                self.observe(name)

    def result(self, now):
        profiles = defaultdict(list)
        destinations = defaultdict(set)
        observations = defaultdict(list)
        identities = defaultdict(set)
        for e in self.items:
            if e.profile:
                profiles[e.kind].append(e)
            else:
                observations[(e.kind, e.url, e.aliases if not e.url else ())].append(e)
                if e.url:
                    destinations[e.url].add(e.kind)
                    if e.networks and not e.incomplete:
                        target = urlsplit(e.url)
                        ip = ipaddress.ip_address(target.hostname)
                        for alias in e.aliases:
                            identities[(e.kind, alias, ip.version, target.scheme, target.port)].add(ip)
        rows = []
        used = set()
        for (kind, url, _), group in observations.items():
            aliases = {n for e in group for n in e.aliases}
            target = urlsplit(url)
            addresses = {url} if url else set()
            if url:
                for name in aliases:
                    addresses.add(f"{target.scheme}://{name}" + (f":{target.port}" if target.port else ""))
            same = [p for p in profiles[kind] if p.url and p.url in addresses]
            compare = same or profiles[kind]
            if any(e.conflict for e in group) or len(destinations[url]) > 1:
                status = "conflict"
            elif same:
                status = "duplicate" if _duplicate(same) else "configured"
                used.update((p.kind, p.profile, p.url) for p in same)
            elif all(e.incomplete for e in group):
                status = "incomplete"
            elif any(len(identities[(kind, a, v, target.scheme, target.port)]) > 1
                     for a in aliases for v in (4, 6)):
                status = "duplicate"
            elif compare:
                networks = tuple({n for e in group for n in e.networks})
                status = "other_network" if _outside(compare, networks, target.hostname) else "changed"
            elif len({e.aliases for e in group if e.aliases}) > 1 and len({e.source for e in group}) == 1:
                status = "duplicate"
            else:
                status = "new"
            rows.append(self.row(kind, url, group, compare, status))
        # Configured targets are evidence even in an installation without host
        # integration. Keep a single result per service and projected endpoint.
        existing = defaultdict(list)
        for kind, entries in profiles.items():
            for e in entries:
                if (kind, e.profile, e.url) not in used:
                    existing[(kind, e.url if not e.hidden else "")].append(e)
        for (kind, url), group in existing.items():
            status = "duplicate" if url and _duplicate(group) else "configured"
            rows.append(self.row(kind, url, group, group, status))
        rows.sort(key=lambda r: (r["status"] == "configured", not r["actionable"], r["label"].casefold(),
                                 r["url"], r["id"]))
        return dict(candidates=rows[:LIMIT], sources=list(self.sources.values()), conflicts=self.issues, edges=self.edges, checked=now,
                    total=len(rows), truncated=len(rows) > LIMIT or self.truncated)

    def row(self, kind, url, group, profiles, status):
        evidence = group + profiles if status in ("configured", "duplicate") else group
        origins = sorted({self.sources[x.source]["label"] for x in evidence})
        aliases = sorted({alias for x in group for alias in x.aliases})[:16]
        ids = sorted({p.profile for p in profiles})[:32]
        alternatives = sorted({p.url for p in profiles if not p.hidden and p.url and p.url != url})[:12]
        message = MESSAGES[status]
        if status in ("new", "changed", "other_network") and all(e.inferred for e in group):
            message += " Der Port stammt aus der Vorlage."
        return dict(id=digest([kind, url, aliases, ids])[:24], kind=kind,
                    label=self.labels.get(kind, kind.capitalize()), url=url, aliases=aliases,
                    alternatives=alternatives, origin=" · ".join(origins), origins=origins,
                    profileIds=ids, status=status, message=message, actionable=status == "new" and bool(url))


def _duplicate(items):
    # A shared server across two modules is expected. Multiple independent
    # profiles for the same URL within a module require a conscious choice.
    groups = defaultdict(set)
    for p in items:
        if p.target:
            groups[(p.source, p.profile.split(":")[0] if ":" in p.profile else "", p.target)].add(p.profile)
    return any(len(ids) > 1 for ids in groups.values())


def _outside(profiles, networks, host):
    if not networks:
        return False
    candidate = ipaddress.ip_address(host)
    known = []
    for profile in profiles:
        try:
            ip = ipaddress.ip_address(urlsplit(profile.url).hostname or "")
        except ValueError:
            continue
        if _network(ip):
            known.append(ip)
    return bool(known) and not any(ip in n and candidate in n for ip in known for n in networks)


def _build(store, ops, refresh):
    inv = Inventory()
    now = int(time.time())
    inv.collect("core", "Verbindungen", lambda: inv.core(store))
    inv.collect("folders", "Ordnerzuordnungen", lambda: inv.folders(store))
    inv.collect("podcasts", "Podcasts", lambda: inv.podcasts(store))
    inv.collect("environment", "Servervorgaben", inv.environment)
    directory = {}
    if ops is not None:
        for key, label, reader in (
            ("media", "Medienprofile", inv.media), ("dav", "DAV-Konten", inv.dav),
            ("books", "Buchquellen", inv.books),
            ("reports", "Wartungsmeldungen", inv.reports), ("ntfy", "ntfy", inv.ntfy),
        ):
            inv.collect(key, label, partial(reader, ops))
        for key, label in (("ai22", "KI-Anbieter"), ("care22", "Medienpflege"),
                           ("series22", "Buchkataloge"), ("music", "Musik")):
            inv.collect(key, label, partial(inv.modules, ops, key))
        inv.collect("passive", "Gespeichertes Inventar",
                    lambda: inv.passive(ops.get(inventory31.PASSIVE, {}), now))

        def saved():
            cfg = ops.get(inventory31.KEY, {})
            inv.directory(cfg, now)
            directory.update(cfg)
        inv.collect("directory", "Private Diensterkennung", saved)
        inv.collect("docker_watch", "Docker-Bestand in ntfy", lambda: inv.docker_watches(ops, now))

    # File paths are fixed by the inventory adapter, never supplied by a caller.
    # Respect disabled sources, private CIDRs and manually hidden Docker names.
    for source, label in (("docker", "Docker-Datei"), ("dnssd", "DNS-SD-Datei")):
        if directory.get("enabled") and source in directory.get("sources", []):
            inv.collect(source, label, partial(inv.mounted, source, [inventory31._net(directory["network"])]))
    inv.collect("host", "Hostbrücke", lambda: inv.host(store, now, refresh))
    return inv.result(now)


def public(store, ops=None):
    """No changes, DNS, HTTP or access to the host bridge on normal page loads."""
    return _build(store, ops if ops is not None else getattr(store, "operations", None), False)


def handle(action, payload, store, ops=None):
    if action != "refresh" or payload != {}:
        raise ValueError("Für die Erkennung sind keine Zieladressen oder Zugangsdaten erforderlich.")
    return _build(store, ops if ops is not None else getattr(store, "operations", None), True)
