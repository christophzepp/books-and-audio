"""Approved Docker and DNS-SD inventory with optional Docker DNS. No port probes."""
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from urllib.parse import urlsplit

from inventory25 import CATALOG, NETWORKS

ROOT = Path("/service-inventory")
KEY = "arr31.inventory"
DEFAULT = dict(enabled=False, aliases=[], sources=[], network="", interval=900, revision=0)
SOURCES = {"docker": "Docker", "dnssd": "DNS-SD", "docker_dns": "Docker-DNS"}
RESOLV = Path("/etc/resolv.conf")

# arr-mcp/src/discovery/addresses.ts (lookupWithin, pickPrivate) adapted
# for a strict list of single-label service aliases and one Docker resolver.
_DOCKER_DNS = r"""
import {Resolver} from 'node:dns/promises';
import {readFileSync} from 'node:fs';
const {names,family}=JSON.parse(readFileSync(0,'utf8'));
const resolver = new Resolver({timeout:1000,tries:1});
resolver.setServers(['127.0.0.11']);
const found=Object.create(null);
let offset=0;
async function read(){
  while(offset<names.length){
    const name=names[offset++];
    try{
      const answer=family===4?await resolver.resolve4(name+'.'):await resolver.resolve6(name+'.');
      found[name]=answer.slice(0,32);
    }catch(error){
      found[name]=['ENOTFOUND','ENODATA'].includes(error.code)?[]:null;
    }
  }
}
await Promise.all(Array.from({length:3},read));
process.stdout.write(JSON.stringify(found));
"""


def _catalog():
    import arr23
    return sorted(name for name, (kind, _) in CATALOG.items() if kind in arr23.SURFACE["services"])


def _aliases(values):
    allowed = _catalog()
    if (not isinstance(values, list) or not 1 <= len(values) <= 12
            or any(name not in allowed for name in values) or len(set(values)) != len(values)):
        raise ValueError("Bitte 1 bis 12 bekannte Docker-Dienste einzeln freigeben.")
    return sorted(values)


def _docker_dns(net, values):
    names = _aliases(values)
    resolvers = [row[1:] for line in RESOLV.read_text().splitlines()
                 if (row := line.split("#", 1)[0].split()) and row[0] == "nameserver"]
    if resolvers != [["127.0.0.11"]]:
        raise ValueError
    proc = subprocess.run(
        ["node", "--max-old-space-size=64", "--input-type=module", "-e", _DOCKER_DNS],
        input=json.dumps(dict(names=names, family=net.version)).encode(),
        env={"NODE_ENV": "production", "PATH": os.defpath + ":/usr/local/bin"},
        check=True, capture_output=True, timeout=6)
    result = json.loads(proc.stdout)
    if not isinstance(result, dict) or set(result) != set(names):
        raise ValueError
    rows, issues = {}, {}
    for name in names:
        addresses = result[name]
        if addresses is None:
            issues[name] = "DNS-Anfrage fehlgeschlagen"
            continue
        if not isinstance(addresses, list) or len(addresses) > 32:
            raise ValueError
        if not addresses:
            issues[name] = "Kein Eintrag für diesen Adresstyp"
        for value in addresses:
            if not isinstance(value, str) or "%" in value:
                raise ValueError
            ip = ipaddress.ip_address(value)
            if ip not in net or (net.version == 4 and net.prefixlen < 31 and
                                 ip in (net.network_address, net.broadcast_address)):
                issues[name] = "Adresse außerhalb des zulässigen Bereichs verworfen"
                continue
            kind, port = CATALOG[name]
            host = f"[{ip}]" if net.version == 6 else str(ip)
            rows.setdefault((kind, f"http://{host}:{port}"), set()).add(name)
    return rows, issues


def _document(kind):
    fd = os.open(ROOT / (kind + ".json"), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as fp:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        data = fp.read(1048577)
    if len(data) > 1048576:
        raise ValueError
    return json.loads(data)


def _source(kind):
    docs = _document(kind)
    if not isinstance(docs, list) or len(docs) > 500:
        raise ValueError
    for doc in docs:
        if kind == "docker":
            group = doc.get("Containers", {})
            if len(group) > 500:
                raise ValueError
            for item in group.values():
                for ip in ("IPv4Address", "IPv6Address"):
                    if item.get(ip):
                        yield item["Name"], item[ip].split("/")[0], None, False
        else:
            yield doc["service"], doc["address"], doc["port"], doc.get("tls", False)


def _net(text):
    net = ipaddress.ip_network(text)
    if not any(n.version == net.version and net.subnet_of(n) for n in NETWORKS):
        raise ValueError("Nur private Netze freigeben.")
    return net


def _discover(cfg):
    net = _net(cfg["network"])
    entries, failures, links, issues = {}, [], {}, {}
    for kind in cfg["sources"]:
        if kind == "docker_dns":
            try:
                links, issues = _docker_dns(net, cfg.get("aliases"))
            except (OSError, ValueError, subprocess.SubprocessError, RecursionError):
                failures.append(SOURCES[kind])
            else:
                for pair, aliases in links.items():
                    entries.setdefault(pair, []).append("Docker-DNS · " + ", ".join(sorted(aliases)))
            continue
        found = {}
        try:
            for i, (name, host, port, tls) in enumerate(_source(kind)):
                if i > 999 or type(tls) is not bool or not isinstance(host, str) or "%" in host:
                    raise ValueError
                ip = ipaddress.ip_address(host)
                if ip not in net:
                    continue
                names = {CATALOG[t] for t in re.split("[-._]", name.lower()) if t in CATALOG}
                if len(names) != 1:
                    continue
                service, default = names.pop()
                if kind == "docker":
                    port = default
                if type(port) is not int or not 1 <= port <= 65535:
                    raise ValueError
                url = ("https" if tls else "http") + "://" + (f"[{ip}]" if ip.version == 6 else str(ip))
                url += ":" + str(port)
                found[(service, url)] = SOURCES[kind]
        except (OSError, ValueError, KeyError, TypeError, RecursionError, AttributeError):
            failures.append(SOURCES[kind])
        else:
            for pair, origin in found.items():
                entries.setdefault(pair, []).append(origin)
    return dict(checked=int(time.time()), failures=failures, issues=issues, candidates=[
        dict(kind=k, url=u, aliases=sorted(links.get((k, u), ())), origin=" + ".join(v)) for (k, u), v in sorted(entries.items())])


def refresh(ops, force=False):
    _tick33(ops)
    old = ops.get(KEY, DEFAULT)
    if not old["enabled"] or not force and int(time.time()) - old.get("checked", 0) < old["interval"]:
        return
    new = _discover(old)
    with ops.transaction() as con:
        if ops.get(KEY, {}, con) == old:
            ops.put(KEY, dict(old, **new), con)


def handle(ctx, data, config, save=False):
    import arr23
    ops = ctx["ops"]
    if "passive33" in data:
        return _passive33(ops, data, config, save)
    if save:
        with ops.transaction() as con:
            cfg = ops.get(KEY, DEFAULT, con)
            if data.get("inventoryRevision") != cfg["revision"]:
                raise ValueError("Verzeichnis geändert. Neu laden.")
            new = dict(DEFAULT, revision=cfg["revision"] + 1)
            if data["enabled"] is True:
                interval, sources = data["interval"], data["sources"]
                if (data.get("confirmed") is not True or type(interval) is not int or
                        not 60 <= interval <= 86400 or not isinstance(sources, list) or
                        not sources or len(sources) > len(SOURCES) or
                        any(not isinstance(k, str) or k not in SOURCES for k in sources)
                        or not isinstance(data["network"], str)):
                    raise ValueError("Privates Netz, Verzeichnisse und Intervall prüfen.")
                if "docker_dns" in sources:
                    if data.get("dnsConsent") is not True:
                        raise ValueError("Die Namensauflösung über Docker muss bestätigt sein.")
                    new["aliases"] = _aliases(data.get("aliases"))
                new.update(network=str(_net(data["network"])), enabled=True,
                           interval=interval, sources=sorted(set(sources)))
            elif data["enabled"] is not False:
                raise ValueError
            ops.put(KEY, new, con)
    refresh(ops, data.get("refresh") is True or save)
    cfg = ops.get(KEY, DEFAULT)
    existing = list(arr23._instances(config["services"]))
    rows = []
    for row in cfg.get("candidates", []):
        kind = row["kind"]
        if kind not in arr23.SURFACE["services"]:
            continue
        profiles = [(i, s) for i, s in existing if i.split("/")[0] == kind]
        def norm(address):
            u = urlsplit(address)
            return u.scheme, u.hostname, u.port or (443 if u.scheme == "https" else 80), u.path.rstrip("/")
        scheme, _, port, path = norm(row["url"])
        endpoints = {(scheme, alias, port, path) for alias in row.get("aliases", [])}
        endpoints.add(norm(row["url"]))
        same = next((i for i, s in profiles if norm(s["url"]) in endpoints), None)
        status = "added" if same else "new" if not profiles else (
            "maybe-second" if arr23.SURFACE["services"][kind].get("multi") else "configured")
        rows.append(dict(row, status=status, instanceId=same))
    return dict(cfg, catalog=_catalog(), candidates=rows)


# Passive Docker inventories. No resolver, sockets or profile connectivity checks.
PASSIVE = "arr33.inventory"
EMPTY33 = dict(revision=0, networks=[], records=[], rules=[], source="", interval=0)
_LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,126}")


def _label(value):
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise ValueError("Docker-Namen und Aliase prüfen.")
    return value.lower()


def _inspect(docs):
    """Project docker network inspect data on the host. Ignore all configuration."""
    if isinstance(docs, dict):
        docs = docs.get("rows", [docs])
    if not isinstance(docs, list) or len(docs) > 1000:
        raise ValueError
    for doc in docs:
        if "Containers" not in doc:
            yield {k: doc[k] for k in ("name", "address", "aliases", "port", "tls") if k in doc}
            continue
        for item in (doc["Containers"] or {}).values():
            name = item["Name"].removeprefix("/")
            aliases = item.get("Aliases") or item.get("DNSNames") or []
            for key in ("IPv4Address", "IPv6Address"):
                if item.get(key):
                    yield dict(name=name, address=item[key], aliases=aliases)


def _networks(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= 16
            or any(not isinstance(n, str) or "/" not in n or len(n) > 64 or "%" in n for n in values)):
        raise ValueError("Bitte bis zu 16 private IPv4- oder IPv6-Netze in CIDR-Schreibweise angeben.")
    return list(dict.fromkeys(_net(n) for n in values))


def _records(rows, nets):
    seen = set()
    result = []
    skipped = 0
    for i, row in enumerate(rows):
        if (i >= 1000 or not isinstance(row, dict) or not {"name", "address"} <= row.keys()
                or row.keys() - {"name", "address", "aliases", "port", "tls"}):
            raise ValueError("Nur bereinigte Inventare mit bis zu 1.000 Adressen sind zulässig.")
        name = _label(row["name"])
        addr = row["address"]
        if not isinstance(addr, str) or "%" in addr or len(addr) > 64:
            raise ValueError
        ip = ipaddress.ip_interface(addr).ip
        if not any(ip in net and not (net.version == 4 and net.prefixlen < 31 and
                   ip in (net.network_address, net.broadcast_address)) for net in nets):
            skipped += 1
            continue
        aliases = row.get("aliases", [])
        port, tls = row.get("port"), row.get("tls", False)
        if (not isinstance(aliases, list) or len(aliases) > 16 or type(tls) is not bool
                or port is not None and (type(port) is not int or not 1 <= port <= 65535)):
            raise ValueError
        aliases = sorted({_label(a) for a in aliases} - {name})
        key = name, str(ip), tuple(aliases), port, tls
        if key not in seen:
            seen.add(key)
            result.append(dict(name=name, address=str(ip), aliases=aliases, port=port, tls=tls))
    return result, skipped


def _mount(nets):
    try:
        return _records(_inspect(_document("docker")), nets)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OSError):
        raise ValueError("docker.json fehlt, ist größer als 1 MiB oder enthält ungültige Einträge.") from None


def _tick33(ops):
    cfg = ops.get(PASSIVE, EMPTY33)
    now = int(time.time())
    if (cfg["source"] != "docker" or not cfg["interval"]
            or now - cfg.get("attempt", 0) < cfg["interval"]):
        return
    update = dict(cfg, attempt=now)
    try:
        rows, skipped = _mount(_networks(cfg["networks"]))
        update.update(records=rows, skipped=skipped, checked=now, failure=False)
    except ValueError:
        update["failure"] = True  # Retain the last good export on a bad replacement.
    with ops.transaction() as con:
        if ops.get(PASSIVE, {}, con) == cfg:
            ops.put(PASSIVE, update, con)


def _rules(values, defaults, profiles, old):
    if not isinstance(values, list) or len(values) > 500:
        raise ValueError
    rules = {}
    for value in values:
        if not isinstance(value, dict) or set(value) != {"name", "target", "port", "tls"}:
            raise ValueError
        name, target = _label(value["name"]), value["target"]
        port = value["port"]
        if (name in rules or not isinstance(target, str) or type(value["tls"]) is not bool
                or port is not None and (type(port) is not int or not 1 <= port <= 65535)
                or target not in defaults and target != "ignore" and not (
                    target.startswith("profile:") and target[8:] in profiles or value in old)):
            raise ValueError("Profil, Dienst und Port der Zuordnung prüfen.")
        rules[name] = dict(value, name=name)
    return list(rules.values())


def _hosts(entries):
    """Normalize endpoints as in arr-mcp/src/discovery/match.ts, without DNS."""
    result = {}
    for key, item in entries:
        url = urlsplit(item["url"])
        host = url.hostname
        try:
            host = str(ipaddress.ip_address(host))
        except ValueError:
            pass
        result[key] = (host, url.port or (443 if url.scheme == "https" else 80), url.scheme == "https")
    return result


def _classify(cfg, traits, profiles, defaults):
    # Keep both families and all interfaces of one Docker name on the same row.
    buckets = {}
    rules = {rule["name"]: rule for rule in cfg["rules"]}
    for item in cfg["records"]:
        key = item["name"], item["port"], item["tls"]
        group = buckets.setdefault(key, (set(), set()))
        group[0].add(item["address"])
        group[1].update(item["aliases"])
    for (name, port, tls), (addresses, aliases) in sorted(buckets.items(), key=lambda p: str(p[0])):
        labels = {name} | aliases
        rule = rules.get(name)
        target = rule["target"] if rule else ""
        matches = {CATALOG[token][0] for alias in labels for token in re.split("[-._]", alias)
                   if token in CATALOG and CATALOG[token][0] in defaults}
        references = [key for key, (host, _, _) in profiles.items() if host in labels | addresses]
        instance = None
        kind = None
        if target == "ignore":
            status = "ignored"
        elif target.startswith("profile:"):
            instance = target[8:]
            status = "assigned" if instance in profiles else "missing"
            if instance in profiles:
                kind = instance.split("/")[0]
                _, port, tls = profiles[instance]
        else:
            if target:
                kind, port, tls = target, rule["port"] or port, rule["tls"]
            elif len(matches) == 1:
                kind = next(iter(matches))
            elif not matches and len(references) == 1:
                key = references[0]
                kind = key.split("/")[0]
                if port is None:
                    _, port, tls = profiles[key]
            if kind:
                port = port or defaults[kind]
                same = [key for key in references if key.split("/")[0] == kind
                        and profiles[key][1:] == (port, tls)]
                if len(same) == 1:
                    instance, status = same[0], "added"
                elif len(same) > 1:
                    status = "ambiguous"
                elif not any(key.split("/")[0] == kind for key in profiles):
                    status = "new"
                else:
                    status = "maybe-second" if traits[kind].get("multi") else "configured"
            else:
                status = "ambiguous" if matches or references else "unknown"
        urls = []
        if kind:
            for host in sorted(addresses):
                endpoint = "[" + host + "]" if ":" in host else host
                urls.append(("https" if tls else "http") + "://" + endpoint + ":" + str(port))
        yield dict(name=name, aliases=sorted(aliases), addresses=sorted(addresses), kind=kind,
                   instanceId=instance, urls=urls, status=status)


def _passive33(ops, data, config, save):
    import arr23
    from operations22 import digest

    mode = data["passive33"]
    if mode not in (("save", "clear") if save else ("read", "review")):
        raise ValueError
    old = cfg = ops.get(PASSIVE, EMPTY33)
    traits = arr23.SURFACE["services"]
    profiles = _hosts(arr23._instances(config["services"]))
    defaults = {k: port for k, port in CATALOG.values() if k in traits}
    proof = None
    if mode != "read":
        if data.get("inventoryRevision") != old["revision"]:
            raise ValueError("Das Inventar wurde zwischenzeitlich geändert. Bitte neu laden.")
        if mode == "clear":
            cfg = dict(EMPTY33)
        else:
            nets = _networks(data.get("networks"))
            source = data.get("source")
            interval = data.get("interval", 0)
            if source == "docker":
                if type(interval) is not int or interval and not 60 <= interval <= 86400:
                    raise ValueError("Intervall 0 oder 60 bis 86.400 Sekunden wählen.")
                rows, skipped = _mount(nets)
            elif source == "file" and not interval:
                records = data.get("records", old["records"] if old["source"] == "file" else None)
                if not isinstance(records, list) or not records:
                    raise ValueError("Mindestens eine bereinigte Adresse auswählen.")
                rows, skipped = _records(records, nets)
                if not rows:
                    raise ValueError("Keine Adresse im freigegebenen Netz.")
            else:
                raise ValueError
            rules = _rules(data.get("rules", old["rules"]), defaults, profiles, old["rules"])
            cfg = dict(source=source, records=rows, skipped=skipped, networks=list(map(str, nets)),
                       interval=interval, rules=rules, revision=old["revision"])
            proof = digest([cfg, profiles])
            if save and data.get("proof") != proof:
                raise ValueError("Auswahl, Regeln oder Inventar geändert. Vorschau erneut prüfen.")
        if save:
            if data.get("confirmed") is not True:
                raise ValueError("Inventar ausdrücklich bestätigen.")
            now = int(time.time())
            cfg.update(revision=old["revision"] + 1, checked=now, attempt=now)
            with ops.transaction() as con:
                if ops.get(PASSIVE, EMPTY33, con) != old:
                    raise ValueError("Inventar geändert. Bitte neu laden.")
                ops.put(PASSIVE, cfg, con)
    return dict({k: v for k, v in cfg.items() if k != "records"},
                defaults=defaults, profiles=sorted(profiles), proof=proof if not save else None,
                candidates=list(_classify(cfg, traits, profiles, defaults)))
