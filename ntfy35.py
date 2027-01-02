"""Revisioned notification settings and an independent, durable delivery worker."""

import hmac
import json
import os
import re
import secrets
import sys
import time
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

import notify24
import hibiscus38
import releases35
from operations22 import digest, dump

CONFIG = "ntfy35.config"
RUNTIME = "ntfy35.runtime"
SECRETS = ("password", "token", "github_token")
KINDS = {
    "books": "Books & Audio",
    "docker": "Docker und Compose",
    "systemd": "Systemdienste",
    "disk": "Freier Platz auf dem Systemlaufwerk",
    "storage": "Datenträger und Einhängepunkte",
    "debian": "Debian-Pakete und Neustart",
    "nextcloud": "Nextcloud-Apps",
    "kopia": "Kopia-Sicherungen",
    "sabnzbd": "SABnzbd-Verlauf",
    "https": "HTTPS und Zertifikatsablauf",
    "github": "GitHub-Releases",
    "tags": "GitHub-Tags",
    "image": "Docker-Image und Tag",
    "inventory": "Docker-Image-Bestand",
}
TOPICS = {
    "server-critical": "Kritische Servermeldungen",
    "server-health": "Serverzustand",
    "server-updates": "Aktualisierungen",
    "snapraid": "Sicherungen und SnapRAID",
    "security": "Sicherheit",
    "requests": "Anfragen",
    "media": "Medien",
}
DEFAULTS = {
    "books": "server-health",
    "docker": "server-health",
    "systemd": "server-health",
    "storage": "server-critical",
    "disk": "server-critical",
    "nextcloud": "server-updates",
    "debian": "server-updates",
    "kopia": "snapraid",
    "sabnzbd": "media",
}
RELEASE = ("image", "tags", "github")
MIN_RELEASE_MINUTES = 15
MAX_QUEUE = 256


def defaults():
    return dict(
        mode="off",
        verify_cache=False,
        url="",
        auth="none",
        username="",
        password="",
        token="",
        github_token="",
        zone="Europe/Berlin",
        quiet_start="",
        quiet_end="",
        categories=[
            dict(id=k, name=n, topic=k, enabled=True, priority=0, tags="") for k, n in TOPICS.items()
        ],
        watches=[
            dict(
                id=k,
                kind=k,
                category=c,
                enabled=k == "books",
                minutes=360 if k in ("nextcloud", "debian") else 1,
                minimum=48 if k == "kopia" else 5,
                target="",
                tag="",
                prerelease=False,
                stable=False,
                start="00:15" if k in ("nextcloud", "debian") else "",
                include=[],
                exclude=[],
            )
            for k, c in DEFAULTS.items()
        ],
    )


def check(valid, message="Bitte die ntfy-Einstellungen prüfen."):
    if not valid:
        raise ValueError(message)


def string(s, limit=128, required=False):
    check(
        isinstance(s, str) and len(s) <= limit and s.isprintable() and (not required or s.strip()),
        "Ein Feld ist leer, zu lang oder enthält ungültige Zeichen.",
    )
    return s.strip()


def identifier(v):
    check(re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", string(v, 48)), "Ungültige Kennung.")
    return v.strip()


def number(v, lo, hi):
    check(type(v) is int and lo <= v <= hi, f"Bitte eine ganze Zahl zwischen {lo} und {hi} eingeben.")
    return v


def boolean(v):
    check(type(v) is bool)
    return v


def filter_list(v):
    check(type(v) is list and len(v) <= 1024)
    return sorted(set(string(i, 255, True) for i in v))


def allowed(name):
    return sorted(
        {
            h.strip().lower()
            for h in os.environ.get(name, "ntfy.sh,discord.com" if name == "BA22_NOTIFY_HOSTS" else "").split(
                ","
            )
            if h.strip()
        }
    )


def endpoint(value, *, tls=False):
    s = string(value, 512, True)
    try:
        p = urlsplit(s)
        port = p.port
    except ValueError:
        raise ValueError("Ungültige Serveradresse.") from None
    check(
        p.scheme == "https"
        and p.hostname
        and not set(s).intersection("?#\\")
        and p.username is None
        and not any(ch.isspace() for ch in s)
        and port != 0
        and not p.netloc.endswith(":")
        and (tls or p.path in ("", "/")),
        "HTTPS-Adresse ohne Zugangsdaten, Abfrage oder Fragment angeben. ntfy benötigt die Basisadresse.",
    )
    if tls:
        check(p.hostname in allowed("BA35_HTTPS_HOSTS"), "Prüfziel über BA35_HTTPS_HOSTS freigeben.")
    else:
        notify24.host_allowed(p.hostname)
    return s if tls else s.rstrip("/")


def category(row):
    check(isinstance(row, dict))
    topic = string(row.get("topic"), 64)
    check(
        re.fullmatch(r"[A-Za-z0-9_-]+", topic)
        and topic.lower()
        not in (
            "app",
            "settings",
            "docs",
            "static",
            "file",
            "v1",
            "config",
            "account",
            "pricing",
            "signup",
            "login",
        ),
        "Bitte ein gültiges, freies ntfy-Thema angeben.",
    )
    tags = [s.strip() for s in string(row.get("tags", ""), 256).split(",") if s.strip()]
    check(len(tags) <= 12 and all(len(s) <= 48 for s in tags), "Höchstens zwölf kurze Tags verwenden.")
    return dict(
        id=identifier(row.get("id")),
        topic=topic,
        name=string(row.get("name"), 100, True),
        enabled=boolean(row.get("enabled")),
        priority=number(row.get("priority", 0), 0, 5),
        tags=",".join(dict.fromkeys(tags)),
        **({"write_only": True} if boolean(row.get("write_only", False)) else {}),
    )


def watch(row, topics):
    check(isinstance(row, dict))
    key = string(row.get("kind"))
    check(key in KINDS and row.get("category") in topics, "Prüfung einer vorhandenen Kategorie zuordnen.")
    health = string(row.get("health_category", ""))
    check(not health or (key in ("kopia", "sabnzbd") and health in topics),
          "Für den ersten Abruffehler eine vorhandene Kategorie wählen.")
    local_sab = boolean(row.get("local_sab", False))
    check(not local_sab or key == "sabnzbd", "Containerpause ist nur für SABnzbd verfügbar.")
    target = string(row.get("target", ""), 512)
    tag = string(row.get("tag", ""))
    if key in RELEASE:
        releases35.validate(key, target, tag)
        if key == "image":
            target, tag = releases35.normalize(key, target, tag)
    elif key == "https":
        target = endpoint(target, tls=True)
        tag = ""
    else:
        target = tag = ""
    low = MIN_RELEASE_MINUTES if key in (*RELEASE, "inventory", "nextcloud", "debian") else 5 if key == "https" else 1
    start = string(row.get("start", ""), 5)
    minutes = number(row.get("minutes"), low, 10080)
    check(
        not start or (1440 % minutes == 0 and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start)),
        "Startzeit im Format HH:MM verwenden. Das Intervall muss einen Tag gleichmäßig teilen.",
    )
    auto_cleanup = boolean(row.get("auto_cleanup", True))
    check(auto_cleanup or key in ("docker", "systemd", "kopia"), "Für diese Prüfung gibt es keine Bereinigung.")
    stable = key == "image" and boolean(row.get("stable", False))
    if stable:
        check(releases35.version_tag(tag), "Für den Versionsvergleich ein stabiles Versions-Tag auswählen.")
    minimum = 5
    if key in ("disk", "kopia", "https"):
        minimum = number(
            row.get("minimum", 48 if key == "kopia" else 5), 1, {"disk": 95, "kopia": 720, "https": 90}[key]
        )
    include, exclude = (filter_list(row.get(k, [])) for k in ("include", "exclude"))
    check(key != "inventory" or not (include or exclude), "Filter beim zugehörigen Docker-Bestand einstellen.")
    reference = string(row.get("hibiscus_reference", ""), 100)
    check(not reference or (key == "inventory" and hibiscus38.REFERENCE.fullmatch(reference)),
          "Im Image-Bestand eine geprüfte Hibiscus-Version mit Digest angeben (Version@sha256:…).")
    check(
        not set(include).intersection(exclude), "Denselben Eintrag nicht gleichzeitig ein- und ausschließen."
    )
    return dict(
        id=identifier(row.get("id")),
        kind=key,
        category=row["category"],
        **({"health_category": health} if health else {}),
        **({"local_sab": True} if local_sab else {}),
        **({"hibiscus_reference": reference} if reference else {}),
        enabled=boolean(row.get("enabled")),
        **({"send": True} if boolean(row.get("send", False)) else {}),
        minutes=minutes,
        start=start,
        stable=stable,
        **({} if auto_cleanup else {"auto_cleanup": False}),
        tag=tag,
        target=target,
        prerelease=key == "github" and boolean(row.get("prerelease", False)),
        minimum=minimum,
        include=include,
        exclude=exclude,
    )


def validate(data, old):
    check(isinstance(data, dict))
    cfg = {
        k: string(data.get(k, "")) for k in ("mode", "auth", "username", "quiet_start", "quiet_end", "zone")
    }
    check(cfg["mode"] in ("off", "observe", "selective", "live") and cfg["auth"] in ("none", "token", "basic"))
    cfg["verify_cache"] = boolean(data.get("verify_cache", old.get("verify_cache", False)))
    try:
        ZoneInfo(cfg["zone"])
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Zeitzone prüfen.") from None
    a, b = cfg["quiet_start"], cfg["quiet_end"]
    check(
        (not a and not b) or (a != b and all(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in (a, b))),
        "Beide Ruhezeiten im Format HH:MM angeben oder beide entfernen.",
    )
    url = string(data.get("url", ""), 512)
    cfg["url"] = endpoint(url) if url else ""
    check(
        cfg["url"] or (cfg["mode"] in ("off", "observe") and cfg["auth"] == "none"), "Zuerst die ntfy-Adresse eintragen."
    )
    for name in SECRETS:
        raw = data.get(name, "")
        check(type(raw) is str and raw.isprintable() and len(raw) <= 1024, "Zugangsdaten prüfen.")
        if name == "github_token":
            cfg[name] = "" if boolean(data.get("clear_github", False)) else raw or old.get(name, "")
            check(not cfg[name] or re.fullmatch(r"[A-Za-z0-9._-]+", cfg[name]), "GitHub-Token prüfen.")
            continue
        required = cfg["auth"] == ("basic" if name == "password" else "token")
        same = (
            old.get("url") == cfg["url"]
            and old.get("auth") == cfg["auth"]
            and (name != "password" or cfg["username"] == old.get("username"))
        )
        cfg[name] = (raw or (old.get(name, "") if same else "")) if required else ""
        check(
            not required or cfg[name], "Zugangsdaten fehlen. Bei Server- oder Benutzerwechsel neu eingeben."
        )
    if cfg["auth"] == "basic":
        check(cfg["username"] and ":" not in cfg["username"], "ntfy-Benutzer prüfen.")
    else:
        cfg["username"] = ""
    check(not cfg["token"] or re.fullmatch(r"[A-Za-z0-9._~-]+", cfg["token"]), "ntfy-Token prüfen.")
    cats, watches = data.get("categories"), data.get("watches")
    check(
        isinstance(cats, list) and len(cats) <= 48 and isinstance(watches, list) and len(watches) <= 256,
        "Bis zu 48 Kategorien und 256 Prüfungen sind möglich.",
    )
    cfg["categories"] = [category(row) for row in cats]
    ids = [c["id"] for c in cfg["categories"]]
    check(
        len(set(ids)) == len(set(c["topic"] for c in cfg["categories"])) == len(ids),
        "Jedes Thema und jede Kennung nur einmal verwenden.",
    )
    cfg["watches"] = [watch(row, ids) for row in watches]
    check(sum(w["kind"] == "inventory" for w in cfg["watches"]) <= 1,
          "Eine Bestandsprüfung erfasst alle aktiven Docker-Prüfungen.")
    check(len({w["id"] for w in cfg["watches"]}) == len(watches), "Doppelte Prüfkennung.")
    check(len(dump(cfg)) <= 63000, "Einstellungen zu lang. Bitte weniger Filter oder Prüfungen auswählen.")
    return cfg


def _books(ops, cfg, w, old):
    from reports22 import LEVELS

    with ops.transaction(False) as con:
        if not old:
            newest = con.execute("SELECT MAX(seq) FROM notices").fetchone()[0] or 0
            return {"seq": newest}, [], dict(summary="Ausgangsstand gespeichert", available=list(LEVELS))
        rows = con.execute(
            "SELECT seq,level,stamp,message FROM notices WHERE seq>? ORDER BY seq LIMIT 51", (old["seq"],)
        ).fetchall()
    events = []
    for n in rows[:50]:
        level = n["level"]
        if level in w["exclude"] or (w["include"] and level not in w["include"]):
            continue
        title = {
            "critical": "Alarm",
            "warning": "Warnung",
            "recovered": "Entwarnung",
            "daily": "Tagesbericht",
            "weekly": "Wochenbericht",
        }.get(level, "Hinweis")
        events.append(
            dict(
                id=digest(["books", n["seq"], n["stamp"]]),
                notice72=n["seq"],level72=level,
                title="Books & Audio · " + title,
                message=n["message"],
                priority={"critical": 5, "warning": 4}.get(level, 3),
                kind="info",
            )
        )
    return (
        {"seq": rows[min(len(rows), 50) - 1]["seq"] if rows else old["seq"]},
        events,
        dict(
            summary=f"{len(events)} neue Meldungen.",
            available=list(LEVELS),
            more=len(rows) > 50,
        ),
    )


def _reserve_books(ops, con, cfg, w, updated, events):
    """Read the other worker's actual claims under the queue's write lock."""
    import reports22
    if not events or not sends(cfg,w):
        return events,False
    topic=categories(cfg)[w["category"]]["topic"]
    target=reports22.ntfy_target(cfg["url"],topic)
    covered=reports22.covers_ntfy(ops,con,target)
    waiting=False
    chosen=[]
    for event in events:
        seq=event.get("notice72")
        if seq is None:
            chosen.append(event)
            continue
        key="notify72."+str(seq)
        owners=ops.get(key,{},con)
        if target in owners:
            continue
        if event["level72"] in covered and con.execute(
                "SELECT 1 FROM notices WHERE seq=? AND sent=0",(seq,)).fetchone():
            # Give an existing report channel priority for buttons and artwork.
            # A configured channel alone is not proof of dispatch. Keep the
            # cursor until a durable claim or a completed report pass exists.
            updated["seq"]=min(updated["seq"],seq-1)
            waiting=True
            continue
        event["delivery72"]=uuid.uuid4().hex
        owners[target]=dict(via="ntfy",id=event["delivery72"])
        ops.put(key,owners,con)
        chosen.append(event)
    return chosen,waiting


def _https(w, old, now):
    import http.client
    import ssl

    parsed = urlsplit(endpoint(w["target"], tls=True))
    conn = http.client.HTTPSConnection(
        parsed.hostname, parsed.port, timeout=5, context=ssl.create_default_context()
    )
    try:
        conn.connect()
        expires = ssl.cert_time_to_seconds(conn.sock.getpeercert()["notAfter"])
        days = int((expires - now) // 86400)
        conn.request("HEAD", parsed.path or "/")
        with conn.getresponse() as response:
            status = response.status
    finally:
        conn.close()
    problem = "http" if status >= 400 else "tls" if days < w["minimum"] else ""
    summary = f"HTTP {status} · Zertifikat noch {days} Tage gültig."
    events = []
    if problem != old.get("problem", ""):
        events.append(
            dict(
                id=digest([w["target"], problem, now]),
                priority=4 if problem else 3,
                title=("HTTPS prüfen · " if problem else "HTTPS wieder in Ordnung · ") + parsed.hostname,
                message=summary,
                kind="problem" if problem else "recovery",
            )
        )
    return {"problem": problem, "http": status, "days": days}, events, dict(summary=summary)


def _image(ops, cfg, w, old, now):
    target, tag = w["target"], w["tag"]
    matches = []
    for docker in cfg["watches"]:
        if docker["kind"] != "docker" or not active(cfg, docker):
            continue
        data = ops.get("ntfy35.images." + docker["id"], {})
        if data.get("at", 0) < now - max(180, docker["minutes"] * 120):
            continue
        matches.extend(
            x
            for x in data.get("rows", [])
            if x.get("target") == target
            and x.get("tag") == tag
            and x.get("os")
            and x.get("architecture")
            and (x.get("id") or x.get("digests"))
        )
    if not matches:
        new, events, details = releases35.poll("image", target, tag, False, old)
        details["summary"] += " · nur Registry, kein aktueller lokaler Vergleich."
        return new, events, details
    updates = []
    remotes = set()
    fetched = {}
    wait = 0
    for image in matches:
        key = (image["os"], image["architecture"], image.get("variant", ""),
               image.get("id") or ",".join(image["digests"]))
        if key not in fetched:
            result = releases35.compare_image(
                target,
                tag,
                image["os"],
                image["architecture"],
                installed_digest=",".join(image.get("digests", [])),
                installed_id=image.get("id", ""),
                variant=image.get("variant", ""),
            )
            wait = max(wait, result.get("retry_after", 0))
            fetched[key] = result
        if fetched[key]["changed"]:
            updates.append(image["name"])
            remotes.add(fetched[key].get("digest"))
    ref = target + ":" + tag
    current = digest([sorted(set(updates)), sorted(set(x["config_id"] for x in fetched.values()))])
    events = []
    if updates and old.get("comparison") != current:
        from images38 import receipt_target
        events.append(
            dict(
                id=digest([ref, current]),
                drydock=receipt_target(target, tag, "digest", next(iter(remotes)), updates)
                        if len(remotes) == 1 else None,
                title="Neues Container-Image · " + ref,
                message="Andere Version verfügbar für " + ", ".join(sorted(set(updates))),
                priority=3,
                kind="update",
            )
        )
    return (
        dict(comparison=current),
        events,
        dict(
            summary=f"{len(set(updates))} von {len(matches)} Containern mit abweichendem Image.",
            comparison_members=sorted(set(x["name"] for x in matches)),
            retry_after=wait,
        ),
    )


def _sab_container_stopped(ops, cfg, now):
    """Keep the Docker outage alarm separate from the history API alert."""
    monitors = [d for d in cfg["watches"] if d["kind"] == "docker" and active(cfg, d)]
    if len(monitors) != 1:
        return False
    with ops.transaction(False) as con:
        wid = monitors[0]["id"]
        state = ops.get("ntfy35.source." + wid, {}, con)
        images = ops.get("ntfy35.images." + wid, {}, con)
        at = images.get("at", 0)
        stamp = state.get("verified_at", 0)
        return bool(stamp and stamp == state.get("since") and 0 <= now - stamp <= 90
                    and stamp <= at <= now and not state.get("issues")
                    and not runtime(ops, con)["status"].get(wid, {}).get("error")
                    and images.get("containers", {}).get("sabnzbd") in
                    ("created", "paused", "exited", "restarting", "dead", "removing"))


def _inventory_due(row, now):
    """Keep the regular slot independent of failed manifest/version catch-ups."""
    regular = row.get("next", 0)
    retry = row.get("retry_at", 0)
    gap = MIN_RELEASE_MINUTES * 60
    if ("retry_at" not in row and row.get("error") and not row.get("more")
            and any(r.get("state") == "Prüffehler" for r in row.get("inventory", []))):
        # A complete pre-62 scan can already contain an outstanding failure.
        retry = row.get("last", 0) + gap
    if retry and max(now, retry) + gap <= regular:
        return retry
    return regular


def probe(ops, cfg, w, old, now, *, preview=False):
    key = w["kind"]
    if key == "inventory":
        import images38

        sources = [d for d in cfg["watches"] if d["kind"] == "docker" and active(cfg, d)]
        rt = runtime(ops)
        row = rt["status"].get(w["id"], {})
        retry = not preview and _inventory_due(row, now) <= now < row.get("next", 0)
        updated, events, details = images38.poll(
            ops, sources, old, now, rt["cooldown"], preview, status=rt["status"],
            hibiscus_reference=w.get("hibiscus_reference", ""), retry_only=retry)
        details["retry_only"] = retry
        return updated, events, details
    if key == "books":
        return _books(ops, cfg, w, old)
    if key == "sabnzbd" and w.get("local_sab") and _sab_container_stopped(ops, cfg, now):
        return old, [], dict(pending=True, deferred=True, retry_after=60,
                             summary="SABnzbd ist gestoppt. Verlauf beim nächsten Abruf prüfen.")
    if key == "https":
        return _https(w, old, now)
    if key == "image":
        new, events, details = _image(ops, cfg, w, old, now)
        if w.get("stable"):
            prior = old.get("stable", {})
            try:
                if releases35.stable_project(w["target"], w["tag"]):
                    pause = runtime(ops)["cooldown"].get("github", 0) - now
                    if pause > 0:
                        raise releases35.ReleaseError("GitHub-Abfragepause aktiv.", provider="github")
                versions, additional, info = releases35.stable(w["target"], w["tag"], prior)
                if additional and details.get("comparison_members"):
                    from images38 import receipt_target
                    claim = receipt_target(w["target"], w["tag"], "tag", info.get("latest"),
                                           details["comparison_members"])
                    additional = [dict(event, drydock=claim) if event["kind"] == "update" else event
                                  for event in additional]
                new["stable"] = versions
                if info.get("github_retry_after"):
                    details["github_retry_after"] = info["github_retry_after"]
                events.extend(additional)
                details["summary"] += " · " + info["summary"]
                details["retry_after"] = max(details.get("retry_after", 0), info.get("retry_after", 0))
            except releases35.ReleaseError as exc:
                # A partial registry response must not suppress a valid digest comparison.
                new["stable"] = prior
                details["partial"] = str(exc)[:180]
                if exc.provider == "github":
                    details["github_retry_after"] = exc.retry_after
                else:
                    if exc.github_retry_after:
                        details["github_retry_after"] = exc.github_retry_after
                    details["retry_after"] = max(details.get("retry_after", 0), exc.retry_after)
        return new, events, details
    if key in RELEASE:
        return releases35.poll(key, w["target"], w["tag"], w["prerelease"], old, cfg["github_token"])
    import maintenance22
    import ntfy_host35

    return ntfy_host35.poll(maintenance22.host, key, w, old)


def _read_record(response):
    """Bound even chunked ntfy responses and distinguish an empty poll from invalid JSON."""
    data = bytearray()
    deadline = time.monotonic() + 5
    for chunk in response.iter_content(chunk_size=1024):
        if time.monotonic() > deadline or len(data) + len(chunk) > 16384:
            raise ValueError("Ungültige ntfy-Antwort.")
        data.extend(chunk)
    if not data.strip():
        return None
    record = json.loads(data)
    if not isinstance(record, dict):
        raise ValueError("Ungültiger ntfy-Beleg.")
    return record


def _receipt(record, sent, started, cfg):
    """Keep only the matching server acknowledgement. Never persist the response body."""
    if not isinstance(record, dict) or record.get("event") != "message":
        return None
    ident, stamp = record.get("id"), record.get("time")
    if not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,64}", ident):
        return None
    if any(cfg.get(k) and (cfg[k] == ident or len(cfg[k]) >= 6 and cfg[k] in ident) for k in SECRETS):
        return None
    if type(stamp) is not int or not started - 60 <= stamp <= int(time.time()) + 60:
        return None
    if any(record.get(k) != sent[k] for k in ("topic", "title", "message")):
        return None
    return dict(id=ident, time=stamp, topic=sent["topic"], cache="unchecked")


def _verify_cache(session, url, kw, receipt, started, cfg):
    """Optional readback. Missing read permission must never replay a POST."""
    params = dict(poll=1, id=receipt["id"], since=receipt["time"] - 1)
    # ntfy may batch cache writes. Retry only an empty, successful GET once.
    for attempt in range(2):
        if attempt:
            time.sleep(1)
        with session.request(
            "GET", url + "/" + receipt["topic"] + "/json", params=params, headers=kw["headers"],
            allow_redirects=False, timeout=(3, 5), stream=True,
        ) as result:
            if result.status_code != 200:
                return False
            record = _read_record(result)
            if record is not None:
                return _receipt(record, kw["json"], started, cfg) == receipt
    return False


def _fresh_result(rt, item, result):
    """A replay of a previously acknowledged ID cannot prove a second delivery."""
    ident = item.get("receipt", {}).get("id")
    if ident and any(row.get("receipt", {}).get("id") == ident for row in rt["history"]):
        del item["receipt"]
        return "unknown"
    return result


def publish(cfg, cat, item):
    """Retry explicit throttling and failed connects only. Never replay a lost receipt."""
    import base64

    item.pop("receipt", None)
    try:
        url = endpoint(cfg["url"])
        options = dict(
            auth=cfg["auth"],
            username=cfg["username"],
            password=cfg["password"],
            token=cfg["token"],
            topics=cat["topic"],
            tags=cat["tags"],
            priority=item["priority"],
        )
        channel = dict(kind="ntfy", endpoint=url, options=options)
        # ntfy strips surrounding whitespace. Compare exactly what goes on the wire.
        method, url, kw = next(notify24.http_requests(channel, item["body"].strip()))
        kw["json"]["title"] = item["title"].strip()
        if kw.pop("auth", None):
            login = (cfg["username"] + ":" + cfg["password"]).encode("utf-8")
            kw["headers"]["Authorization"] = "Basic " + base64.b64encode(login).decode("ascii")
        with requests.Session() as session:
            session.trust_env = False
            session.headers["Accept-Encoding"] = "identity"
            started = int(time.time())
            with session.request(
                method, url, allow_redirects=False, timeout=(3, 5), stream=True, **kw
            ) as result:
                if 200 <= result.status_code < 300:
                    try:
                        receipt = _receipt(_read_record(result), kw["json"], started, cfg)
                    except Exception:
                        # Even a timeout at this point may mean ntfy already published.
                        return "unknown", 0
                    if not receipt or (item.get("challenge") and item["challenge"] in receipt["id"].lower()):
                        return "unknown", 0
                    if not cat.get("write_only") and item.get("verify_cache", cfg.get("verify_cache")) is True:
                        try:
                            confirmed = _verify_cache(session, url, kw, receipt, started, cfg)
                        except Exception:
                            confirmed = False
                        receipt["cache"] = "confirmed" if confirmed else "unconfirmed"
                    item["receipt"] = receipt
                    return "sent", 0
                if result.status_code == 429:
                    return "waiting", max(
                        60,
                        min(
                            86400, releases35.retry_seconds({k.lower(): v for k, v in result.headers.items()})
                        ),
                    )
                return ("unknown" if result.status_code >= 500 else "failed"), 0
    except requests.exceptions.ConnectTimeout:
        return "waiting", 60
    except (ValueError, requests.exceptions.SSLError):
        return "failed", 0
    except Exception:
        return "unknown", 0


def categories(cfg):
    return {c["id"]: c for c in cfg["categories"]}


def active(cfg, w):
    return cfg["mode"] != "off" and w["enabled"] and categories(cfg)[w["category"]]["enabled"]


def sends(cfg, w):
    return bool(w and active(cfg, w) and (
        cfg["mode"] == "live" or (cfg["mode"] == "selective" and w.get("send") is True)
    ))


def _permitted(cfg, item):
    w = next((w for w in cfg["watches"] if w["id"] == item.get("watch")), None)
    if not sends(cfg, w):
        return False
    target = w.get("health_category") if item.get("probe_alert") else w["category"]
    return bool(target and item.get("category") == target and categories(cfg).get(target, {}).get("enabled"))


def route(cfg, w):
    cat = categories(cfg)[w["category"]]
    # Priority belongs to the queued event, tags are rendered at delivery.
    # Neither changes the permitted recipient.
    return (cfg["url"], cfg["auth"], cfg["username"], cat["id"], cat["topic"])


def load(ops, con=None):
    entry = ops.get(CONFIG, {}, con)
    return entry.get("config") or defaults(), entry.get("revision", "initial")


def runtime(ops, con=None):
    return ops.get(RUNTIME, dict(status={}, queue=[], history=[], seen={}, preview={}, cooldown={}), con)


def history(rt, now, item, state):
    entry = dict(at=now, title=item["title"], category=item["category"], state=state)
    if item.get("watch"):
        entry.update(watch=item["watch"], delivery_id=item["id"])
    if state in ("sent", "test") and item.get("receipt"):
        entry["receipt"] = item["receipt"]
    rt["history"].insert(0, entry)
    del rt["history"][100:]
    return entry


def _confirm_receipt(rt, payload, now):
    ident = payload.get("id")
    entry = next((r for r in rt["history"] if r["state"] == "test" and
                  r.get("receipt", {}).get("id") == ident and "_device" in r), None)
    check(entry and entry["at"] <= now < entry["_device"]["until"],
          "Der Prüfcode ist abgelaufen oder nicht mehr gültig.")
    challenge = entry["_device"]
    code = payload.get("code")
    check(isinstance(code, str) and len(code) <= 64, "Bitte den Prüfcode angeben.")
    if hmac.compare_digest(digest([ident, code.strip().lower()]), challenge["proof"]):
        entry["receipt"]["device_at"] = now
        del entry["_device"]
        return "Empfang der Testnachricht per Prüfcode bestätigt."
    challenge["tries"] -= 1
    if not challenge["tries"]:
        del entry["_device"]
        return "Zu viele Fehlversuche. Der Prüfcode ist gesperrt."
    return "Der Prüfcode stimmt nicht überein."


def snapshot(ops, message=""):
    with ops.transaction(False) as con:
        cfg, revision = load(ops, con)
        rt = runtime(ops, con)
    visible = dict(cfg, **{k: "" for k in SECRETS})
    visible.setdefault("verify_cache", False)
    now = ops.clock()
    for entry in rt["history"]:
        # Never include the private verifier in any GUI response or job result.
        challenge = entry.pop("_device", None)
        if challenge and entry["at"] <= now < challenge["until"]:
            entry["receipt"].update(device_until=challenge["until"], device_tries_left=challenge["tries"])
    statuses = {}
    for wid, row in rt["status"].items():
        statuses[wid] = {
            k: row[k]
            for k in ("summary", "available", "last", "next", "error", "pending", "images", "inventory", "more", "backups", "retired61", "retired_backups", "retry_at")
            if k in row
        }
    for wid, row in rt["preview"].items():
        if row.get("last", 0) >= statuses.get(wid, {}).get("last", 0):
            statuses[wid] = dict(row, next=statuses.get(wid, {}).get("next", 0))
    return dict(
        revision=revision,
        config=visible,
        kinds=KINDS,
        status=statuses,
        history=rt["history"],
        secret_saved={k: bool(cfg[k]) for k in SECRETS},
        allowed_hosts=allowed("BA22_NOTIFY_HOSTS"),
        https_hosts=allowed("BA35_HTTPS_HOSTS"),
        message=message,
        overflow=rt.get("overflow", 0),backlog=rt.get("backlog72",0),
        queue=[
            {k: x[k] for k in ("id", "category", "title", "attempts", "state", "next")} for x in rt["queue"]
        ],
    )


def _clean(text, cfg, limit):
    value = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(text))
    for k in SECRETS:
        if cfg[k]:
            value = value.replace(cfg[k], "[verborgen]")
    value = re.sub(r"https?://[^\s]+", "[Adresse]", value, flags=re.I)
    value = re.sub(
        r"(?i)\b(api[_-]?key|token|password|passwort|secret|authorization)\b[\s:=]+(?:bearer\s+|basic\s+)?\S+",
        r"\1 [verborgen]",
        value,
    )
    return value.encode("utf-8")[:limit].decode("utf-8", "ignore")


def _image_delivery(rt, claim, now):
    # A missing or unreadable local report may never suppress an update.
    proof = rt.get("drydock", {})
    if (not claim or not claim.get("members") or proof.get("state") != "ready"
            or not 0 <= now - proof.get("at", 0) <= 180):
        return "direct"
    confirmed = True
    for member in claim["members"]:
        entry = proof.get("receipts", {}).get(member)
        if not entry or entry[0] != claim["key"]:
            return "direct"
        confirmed &= entry[1] is True
    return "covered" if confirmed else "wait"


def _image_deadline(cfg, now):
    local = datetime.fromtimestamp(now, ZoneInfo(cfg["zone"]))
    due = local.replace(hour=9,minute=15,second=0,microsecond=0)
    if local >= due.replace(hour=8,minute=20):
        due += timedelta(days=1)
    return int(due.timestamp())


def _record(rt, cfg, w, events, now, baseline, *, probe_alert=False):
    # State and pending notifications commit together. Multiple overlapping filters
    # for the same topic do not deliver the same event twice.
    cat = categories(cfg)[w["health_category"] if probe_alert else w["category"]]
    items = []
    seen = rt["seen"]
    deliver = sends(cfg, w) and cat["enabled"]
    for event in events:
        key = digest([cat["topic"], event["id"]])
        # A shadow check must not consume the live check's deduplication key.
        if cfg["mode"] == "selective" and not deliver:
            key = digest(["observed", w["id"], key])
        if key in seen:
            continue
        seen[key] = now
        item = dict(
            id=event.get("delivery72") or uuid.uuid4().hex,
            category=cat["id"],
            watch=w["id"],
            **({"probe_alert": True} if probe_alert else {}),
            title=_clean(event["title"], cfg, 180),
            body=_clean(event["message"], cfg, 3400),
            attempts=0,
            state="waiting",
            priority=cat["priority"] or event["priority"],
            next=now,
        )
        if not deliver:
            history(rt, now, item, "observed")
        elif baseline and event["kind"] not in ("problem", "recovery"):
            history(rt, now, item, "skipped")
        else:
            claim = event.get("drydock") if cat["topic"] == "server-updates" else None
            delivery = _image_delivery(rt, claim, now)
            if delivery == "covered":
                history(rt, now, item, "covered")
                continue
            if delivery == "wait":
                item.update(drydock=claim, next=_image_deadline(cfg, now))
            items.append(item)
    if len(seen) > 2048:
        rt["seen"] = dict(sorted(seen.items(), key=lambda kv: kv[1])[-1536:])
    if len(items) > 10 and w["kind"] in ("kopia","sabnzbd"):
        # A burst of failed downloads must retain job labels and reasons.
        groups = []
        for item in items:
            line = item["title"] + " · " + item["body"]
            if not groups or len((groups[-1]["body"] + "\n" + line).encode()) > 3400:
                groups.append(dict(item, title=KINDS[w["kind"]] + f" · {len(items)} Meldungen",
                                   body=line.encode()[:3400].decode("utf-8","ignore")))
            else:
                groups[-1]["body"] += "\n" + line
                groups[-1]["priority"] = max(groups[-1]["priority"],item["priority"])
        items = groups
    elif len(items) > 10 and w["kind"]!="books" and not any("drydock" in item or item["priority"]>=4 for item in items):
        first = items[0]
        first["title"] = KINDS[w["kind"]] + f" · {len(items)} Meldungen"
        first["priority"] = max(e["priority"] for e in items)
        first["body"] = "\n".join(e["title"] for e in items[:15]) + ("\n…" if len(items) > 15 else "")
        items = [first]
    for item in items:
        if len(rt["queue"]) >= MAX_QUEUE:
            # The caller persists these in the same transaction as the source
            # cursor. Keep the active queue bounded even during a long outage.
            rt.setdefault("_spill72",[]).append(item)
            history(rt, now, item, "backlog")
            rt["overflow"] = rt.get("overflow", 0) + 1
        else:
            rt["queue"].append(item)


def _spill(ops,con,rt):
    for item in rt.pop("_spill72",[]):
        rt["serial72"]=rt.get("serial72",0)+1
        key=f"backlog72.{5-item['priority']}.{rt['serial72']:020d}"
        ops.put(key,item,con)
        rt["backlog72"]=rt.get("backlog72",0)+1


def _spooled(ops,con,limit):
    cursor="backlog72."
    while limit>0:
        rows=con.execute("SELECT k,v FROM kv WHERE k>? AND k<'backlog72/' ORDER BY k LIMIT ?",
                         (cursor,min(64,limit))).fetchall()
        if not rows:
            raise ValueError("Rückstau unvollständig. Datenbank prüfen.")
        for key,blob in rows:
            yield key,ops.decode(blob)
            cursor=key
            limit-=1


def _refill(ops,con,rt):
    slots=MAX_QUEUE-len(rt["queue"])
    if slots<=0 or not rt.get("backlog72"):
        return False
    for key,item in _spooled(ops,con,min(slots,rt["backlog72"])):
        rt["queue"].append(item)
        con.execute("DELETE FROM kv WHERE k=?",(key,))
        rt["backlog72"]-=1
    return True


def _source(w):
    return {k: v for k, v in w.items() if not (w["kind"] == "kopia" and k == "minimum") and k not in
            ("enabled", "category", "minutes", "start", "send", "hibiscus_reference", "health_category", "local_sab", "auto_cleanup")}


def _due_after(cfg, w, now):
    if not w.get("start"):
        return now + w["minutes"] * 60
    # Anchor in wall time. During a DST jump skip nonexistent slots and
    # do not execute the same local slot twice during the autumn overlap.
    zone = ZoneInfo(cfg["zone"])
    local = datetime.fromtimestamp(now, zone)
    hour, minute = map(int, w["start"].split(":"))
    interval = w["minutes"]
    current = local.hour * 60 + local.minute
    slot = current + interval - ((current - hour * 60 - minute) % interval)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    for _ in range(1441):
        wanted = midnight + timedelta(minutes=slot)
        at = wanted.timestamp()
        if at > now and datetime.fromtimestamp(at, zone) == wanted:
            return at
        slot += interval
    raise ValueError("Keine gültige Startzeit in dieser Zeitzone.")


def _save(ops, con, cfg, new, rt, now):
    before = {w["id"]: w for w in cfg["watches"]}
    after = {w["id"]: w for w in new["watches"]}
    invalid = set()
    for wid, w in before.items():
        updated = after.get(wid)
        if not updated or _source(w) != _source(updated) or active(cfg, w) != active(new, updated):
            rt["status"].pop(wid, None)
            rt["preview"].pop(wid, None)
            for name in ("source", "images"):
                con.execute("DELETE FROM kv WHERE k=?", ("ntfy35." + name + "." + wid,))
            invalid.add(wid)
        elif w["kind"] == "inventory" and w.get("hibiscus_reference") != updated.get("hibiscus_reference"):
            # Keep unrelated observations, backoff and the current regular slot.
            invalid.add(wid)
            rt["preview"].pop(wid, None)
            name = "ntfy35.source." + wid
            state = ops.get(name, {}, con)
            if state:
                ops.put(name, dict(state, recheck=True), con)
            if active(new, updated):
                row = rt["status"].setdefault(wid, {})
                if not state.get("more") and row.get("next", 0) > now and not updated.get("start") and w["minutes"] == updated["minutes"]:
                    row.setdefault("resume_at", row["next"])
                row.update(next=now, more=True)
        elif wid in rt["status"] and (
            updated["minutes"] != w["minutes"]
            or updated.get("start") != w.get("start")
            or cfg["zone"] != new["zone"]
        ):
            rt["status"][wid].pop("github_resume", None)
            rt["status"][wid]["next"] = _due_after(new, updated, now) if updated.get("start") else now
        if updated and route(cfg, w) != route(new, updated):
            invalid.add(wid)
    for wid, w in after.items():
        if active(new, w) and w.get("start") and wid not in rt["status"]:
            rt["status"][wid] = {"next": _due_after(new, w, now), "summary": "Erste Prüfung geplant."}
    def retain(item):
        check(
            item["state"] != "sending", "Eine Nachricht wird gerade gesendet. Bitte gleich erneut speichern."
        )
        changed_alert_route = item.get("probe_alert") and (
            item["category"] not in categories(cfg) or item["category"] not in categories(new)
            or route(cfg, item) != route(new, item))
        if changed_alert_route or item["watch"] in invalid or not _permitted(new, item):
            history(rt, now, item, "dismissed")
            return False
        return True
    rt["queue"]=[item for item in rt["queue"] if retain(item)]
    if rt.get("backlog72"):
        for key,item in _spooled(ops,con,rt["backlog72"]):
            if not retain(item):
                con.execute("DELETE FROM kv WHERE k=?",(key,))
                rt["backlog72"]-=1
        _refill(ops,con,rt)
    ops.put(CONFIG, dict(config=new, revision=uuid.uuid4().hex), con)


def _require_revision(ops, con, rev):
    cfg, current = load(ops, con)
    check(rev == current, "Einstellungen geändert. Bitte neu laden.")
    return cfg


def _find(rows, key):
    result = next((x for x in rows if x["id"] == key), None)
    check(result is not None, "Dieser Eintrag ist nicht mehr vorhanden.")
    return result


def _provider(w):
    if w["kind"] == "image":
        return w["target"].split("/")[0]
    return "github" if w["kind"] in ("tags", "github") else ""


def _probe_error(key, exc):
    if key == "inventory":
        return "Image-Bestand unvollständig oder widersprüchlich. Docker-Prüfungen kontrollieren."
    if isinstance(exc, releases35.ReleaseError):
        return str(exc)[:180]
    if key == "https":
        return "HTTPS nicht erreichbar. Freigabe, Zertifikat und Ziel prüfen."
    if key in RELEASE:
        return "Abruf fehlgeschlagen. Ziel, Berechtigung und Abfragelimit prüfen."
    if key == "books":
        return "Interne Meldungen konnten nicht gelesen werden."
    return "Hostprüfung nicht verfügbar. Socket, Freigabe und Host-Konfiguration prüfen."


def _observe(ops, cfg, revision, w, now, manual=False):
    key, wid = w["kind"], w["id"]
    source = "ntfy35.source." + wid
    old = ops.get(source, {})
    provider = _provider(w)
    try:
        if manual and key == "inventory":
            updated, events, details = probe(ops, cfg, w, old, now, preview=True)
        else:
            updated, events, details = probe(ops, cfg, w, old, now)
        if details.get("images_unavailable"):
            details.pop("images", None)
            details["partial"] = "Image-Bestand unvollständig. Der letzte gültige Stand bleibt erhalten."
        failure = details.get("partial", "")
    except Exception as exc:
        updated, events = old, []
        failure = _probe_error(key, exc)
        details = dict(retry_after=getattr(exc, "retry_after", 0),
                       github_limited=isinstance(exc, releases35.GitHubRateLimit))
    now = ops.clock()
    with ops.transaction() as con:
        if load(ops, con)[1] != revision:
            return
        rt = runtime(ops, con)
        if (key in ("docker", "kopia") and not manual
                and ops.get(source, {}, con).get("review61") != old.get("review61")):
            # Evidence may have arrived after the poll began. Retry from that cursor.
            return
        previous = rt["status"].get(wid, {})
        if manual:
            previous = rt["preview"].get(wid, previous)
        pending = bool(details.get("pending"))
        delay = int(details.get("retry_after", 0))
        if provider and delay:
            rt["cooldown"][provider] = max(rt["cooldown"].get(provider, 0), now + delay)
        if details.get("github_retry_after"):
            rt["cooldown"]["github"] = max(rt["cooldown"].get("github", 0), now + details["github_retry_after"])
        deferred = bool(details.get("deferred"))
        if not manual and pending and not deferred and previous.get("pending_count", 0) >= 24:
            pending = False
            failure = "Hostprüfung nach mehreren Versuchen ohne Ergebnis."
        summary = details.get("summary", "")
        if details.get("latest"):
            summary += " · " + str(details["latest"])[:128]
        row = dict(
            last=now,
            error=failure,
            summary=summary[:500],
            pending=pending,
            available=details.get("available", previous.get("available", []))[:2000],
        )
        if "images" in details:
            row["images"] = [dict(name=i["name"], image=i["image"]) for i in details["images"][:1000]]
        elif "images" in previous:
            row["images"] = previous["images"]
        if key in ("docker", "systemd", "kopia"):
            audit = "retired_backups" if key == "kopia" else "retired61"
            row[audit] = details.get(audit, previous.get(audit, []))
        if key == "kopia":
            row["backups"] = details.get("backups", previous.get("backups", []))
        if key == "inventory":
            row["inventory"] = details.get("inventory", previous.get("inventory", []))
            row["more"] = bool(details.get("more"))
            row["retry_at"] = details.get("retry_at", 0)
            for registry, until in details.get("registry_pauses", {}).items():
                rt["cooldown"][registry] = max(rt["cooldown"].get(registry, 0), until)
        if manual:
            row["summary"] = ("Probelauf · " + row["summary"]) if not failure else ""
            rt["preview"][wid] = row
        else:
            rt["preview"].pop(wid, None)
            if key=="books" and not failure and events:
                events,waiting=_reserve_books(ops,con,cfg,w,updated,events)
                row["summary"]=f"{len(events)} neue Meldungen." + (" Berichtsversand steht noch aus." if waiting else "")
                if waiting:
                    details["more"]=True
            next_at = now + 8 if pending else now + 2 if details.get("more") else _due_after(cfg, w, now)
            if provider == "github":
                # One catch-up per failure streak, with a full minimum interval
                # on either side. Keep the regular slot even for unanchored watches.
                resume = previous.get("github_resume", 0)
                gap = MIN_RELEASE_MINUTES * 60
                retry = now + max(delay, gap)
                if resume > now:
                    next_at = resume
                elif details.get("github_limited") and not previous.get("failures") and retry + gap <= next_at:
                    row["github_resume"] = next_at
                    next_at = retry
            if key == "inventory" and previous.get("resume_at", 0) > now:
                if details.get("more"):
                    row["resume_at"] = previous["resume_at"]
                else:
                    next_at = min(next_at, previous["resume_at"])
            row["next"] = max(now + delay, next_at)
            if details.get("retry_only"):
                row["next"] = previous["next"]
                if "inventory" not in details:
                    # The host snapshot is stale. Wait for fresh evidence while
                    # keeping the original cursor and full-scan appointment.
                    row["retry_at"] = now + max(60, delay)
                elif row["retry_at"]:
                    row["retry_at"] = max(now + 2, row["retry_at"])
            row["pending_count"] = previous.get("pending_count", 0) + 1 if pending and not deferred else 0
            failures = previous.get("failures", 0)
            # Individual registry errors already carry a one-shot problem and
            # recovery. Keep the separate host alert for snapshot outages only.
            source_failure = "" if key == "inventory" and "inventory" in details else failure
            row["failures"] = failures if pending else failures + 1 if source_failure else 0
            if not pending and (not failure or details.get("partial")):
                if updated != old:
                    ops.put(source, updated, con)
                if "images" in details:
                    rt["drydock"] = details.get("drydock", {})
                    ops.put("ntfy35.images." + wid, dict(at=now, rows=details["images"],
                                                         containers=details.get("containers", {}),
                                                         local_ids=details.get("local_ids", {}),
                                                         disabled=details.get("images_disabled", False)), con)
            # Distinguish provider failure from an individual service incident.
            # The optional app-event route mirrors the host watcher's first
            # retrieval error and its one recovery. Never move a job name,
            # backup or failure reason into the infrastructure health topic.
            health = w.get("health_category")
            limit = 1 if health else 2
            if not pending and ((row["failures"] == limit and source_failure) or
                                (failures >= limit and not source_failure)):
                label = KINDS[key] + " · " + (w["target"] or wid)
                alert = dict(
                    id=digest([wid, now, source_failure]),
                    kind="problem" if source_failure else "recovery",
                    priority=4 if source_failure else 3,
                    title=("Prüfung gestört · " if source_failure else "Prüfung wieder verfügbar · ") + label,
                    message=source_failure or ("Der Docker-Bestand ist wieder verfügbar. Image-Prüfungen laufen separat."
                                               if key == "inventory" else "Die Quelle konnte wieder abgefragt werden."),
                )
                if health:
                    _record(rt, cfg, w, [alert], now, not old, probe_alert=True)
                else:
                    events.append(alert)
            rt["status"][wid] = row
            _record(rt, cfg, w, events, now, not old)
            _spill(ops,con,rt)
        ops.put(RUNTIME, rt, con)


def _quiet(cfg, now):
    a, b = cfg["quiet_start"], cfg["quiet_end"]
    if not a:
        return False
    hm = datetime.fromtimestamp(now, ZoneInfo(cfg["zone"])).strftime("%H:%M")
    return a <= hm < b if a < b else hm >= a or hm < b


def _claim(ops, now):
    with ops.transaction() as con:
        cfg, _ = load(ops, con)
        rt = runtime(ops, con)
        dirty = _refill(ops,con,rt)
        for item in rt["queue"]:
            if item["state"] == "sending" and now - item["next"] >= 120:
                item["state"] = "unknown"
                history(rt, now, item, "unknown")
                dirty = True
        chosen = None
        if cfg["mode"] in ("live", "selective") and rt.get("pause", 0) <= now:
            quiet = _quiet(cfg, now)
            for item in sorted(rt["queue"], key=lambda x: -x["priority"]):
                if item["state"] != "waiting" or item["next"] > now or quiet and item["priority"] < 4:
                    continue
                if not _permitted(cfg, item):
                    continue
                if _image_delivery(rt, item.get("drydock"), now) == "covered":
                    rt["queue"].remove(item)
                    history(rt, now, item, "covered")
                    dirty = True
                    continue
                chosen = item
                item.update(state="sending", next=now, attempts=item["attempts"] + 1)
                dirty = True
                break
        if dirty:
            ops.put(RUNTIME, rt, con)
        return cfg, chosen


def _deliver(ops, now):
    cfg, item = _claim(ops, now)
    if item is None:
        return
    result, delay = publish(cfg, categories(cfg)[item["category"]], item)
    now = ops.clock()
    with ops.transaction() as con:
        rt = runtime(ops, con)
        row = _find(rt["queue"], item["id"])
        result = _fresh_result(rt, item, result)
        if result == "waiting":
            rt["pause"] = now + delay
            if row["attempts"] >= 5:
                result = "failed"
        row.update(
            state=result,
            next=now + max(delay, min(3600, 60 * 2 ** min(6, row["attempts"] - 1)))
            if result == "waiting"
            else 0,
        )
        history(rt, now, item, result)
        if result == "sent":
            # A confirmed manual retry can outlive the 100-row UI history.
            # Retain only the opaque id and acceptance time, never the payload.
            if row.get("retry73"):
                accepted = ops.get("ntfy73.accepted",{},con)
                accepted[row["id"]] = now
                ops.put("ntfy73.accepted",accepted,con)
            rt["queue"].remove(row)
            _refill(ops,con,rt)
        ops.put(RUNTIME, rt, con)


def tick(ctx):
    """One bounded job per pass. The scheduler has a single owner in the maintenance process."""
    ops = ctx["ops"]
    cfg, rev = load(ops)
    if cfg["mode"] == "off":
        return 10
    now = ops.clock()
    rt = runtime(ops)
    if (rt.get("backlog72") and len(rt["queue"])<MAX_QUEUE) or any(
        (x["state"] == "sending" and now - x["next"] >= 120)
        or (
            x["state"] == "waiting"
            and x["next"] <= now
            and now >= rt.get("pause", 0)
            and (x["priority"] >= 4 or not _quiet(cfg, now))
        )
        for x in rt["queue"]
    ):
        _deliver(ops, now)

    def due(w):
        row = rt["status"].get(w["id"], {})
        if w["kind"] == "inventory":
            return _inventory_due(row, now)
        when = max(rt["cooldown"].get(_provider(w), 0), row.get("next", 0))
        # A later provider pause or a restart can move the retry too close
        # to its regular slot. Coalesce them instead of polling twice.
        resume = row.get("github_resume", 0)
        if resume and resume - max(when, now) < MIN_RELEASE_MINUTES * 60:
            return max(when, resume)
        return when

    ready = [w for w in cfg["watches"] if active(cfg, w) and due(w) <= now]
    if ready:
        w = min(ready, key=lambda v: (v["kind"] in (*RELEASE, "inventory"), due(v)))
        _observe(ops, cfg, rev, w, now)
    upcoming = [due(w) - now for w in cfg["watches"] if w["kind"] == "inventory" and active(cfg, w)]
    if ready or any(x["state"] == "waiting" and x["next"] <= now for x in rt["queue"]):
        return 1
    return max(1, min([5, *upcoming]))


def run(ctx, stop):
    while not stop.is_set():
        try:
            delay = tick(ctx)
        except Exception as exc:
            print("ntfy35", type(exc).__name__, file=sys.stderr)
            delay = 15
        stop.wait(delay)


def handle(action, payload, ctx):
    ops = ctx["ops"]
    if action == "state":
        return snapshot(ops)
    check(payload.get("confirm") is True, "Bitte den Vorgang bestätigen.")
    rev = payload.get("revision")
    now = ops.clock()
    with ops.transaction() as con:
        cfg = _require_revision(ops, con, rev)
        rt = runtime(ops, con)
        if action == "save":
            new = validate(payload.get("config"), cfg)
            count = len(rt["queue"])+rt.get("backlog72",0)
            _save(ops, con, cfg, new, rt, now)
            message = "Einstellungen gespeichert."
            removed=count-len(rt["queue"])-rt.get("backlog72",0)
            if removed:
                message += (
                    f" {removed} ausstehende Nachrichten für bisherige Ziele verworfen."
                )
        elif action == "confirm_receipt":
            message = _confirm_receipt(rt, payload, now)
        elif action in ("retry", "dismiss"):
            item = _find(rt["queue"], payload.get("id"))
            check(item["state"] != "sending", "Der Versand läuft bereits.")
            if action == "dismiss":
                rt["queue"].remove(item)
                history(rt, now, item, "dismissed")
                _refill(ops,con,rt)
                message = "Nachricht verworfen."
            else:
                check(item["state"] in ("failed", "unknown") and _permitted(cfg, item))
                item.update(state="waiting", attempts=0, next=now, retry73=True)
                history(rt, now, item, "retry")
                message = "Nachricht erneut vorgemerkt."
        elif action == "check":
            w = _find(cfg["watches"], payload.get("id"))
            check(
                rt["cooldown"].get(_provider(w), 0) <= now,
                "Der Anbieter hat die Abfragen vorübergehend begrenzt.",
            )
            message = "Probelauf ohne Versand durchgeführt."
        elif action == "test":
            cat = _find(cfg["categories"], payload.get("id"))
            check(not cat.get("write_only"), "Für dieses Thema sind Testmeldungen und Kontrollabrufe gesperrt.")
            if cfg["mode"] == "observe":
                check(payload.get("one_shot") is True and payload.get("verify_cache") is True,
                      "Einmaligen Test mit Kontrollabruf ausdrücklich bestätigen.")
                check(cfg["url"] and (cfg["auth"] == "token" and cfg["token"] or
                                      cfg["auth"] == "basic" and cfg["username"] and cfg["password"]),
                      "Für diesen Test zuerst den ntfy-Zugang einrichten.")
            else:
                check(cfg["mode"] in ("live", "selective"), "Zuerst Versand aktivieren.")
            check(cat["enabled"], "Zuerst die Kategorie aktivieren.")
        else:
            raise ValueError("Unbekannte ntfy-Aktion.")
        if action not in ("check", "test"):
            ops.put(RUNTIME, rt, con)
    if action == "check":
        _observe(ops, cfg, rev, w, now, True)
    elif action == "test":
        code = secrets.token_hex(6)
        test = dict(
            title="Books & Audio · Test",
            body="Testnachricht für " + cat["name"] + " · Prüfcode " + code,
            challenge=code,
            priority=cat["priority"] or 3,
            category=cat["id"],
            verify_cache=boolean(payload.get("verify_cache", False)),
        )
        result, _ = publish(cfg, cat, test)
        with ops.transaction() as con:
            rt = runtime(ops, con)
            result = _fresh_result(rt, test, result)
            entry = history(rt, ops.clock(), test, "test" if result == "sent" else result)
            if "receipt" in entry:
                ident = entry["receipt"]["id"]
                entry["_device"] = dict(proof=digest([ident, code]), until=entry["at"] + 600, tries=5)
            ops.put(RUNTIME, rt, con)
        message = {
            "sent": "ntfy hat die Testnachricht bestätigt. Der Geräteempfang ist damit offen.",
            "waiting": "Versand begrenzt. Bitte später testen.",
            "unknown": "Keine Bestätigung. Bitte das Thema vor erneutem Test prüfen.",
            "failed": "Test fehlgeschlagen. Server, Thema und Zugangsdaten prüfen.",
        }[result]
        cache = test.get("receipt", {}).get("cache")
        if cache == "confirmed":
            message = "Testnachricht von ntfy bestätigt und zurückgelesen. Der Geräteempfang ist offen."
        elif cache == "unconfirmed":
            message = "ntfy hat die Testnachricht bestätigt. Der Kontrollabruf blieb ohne Nachweis."
    return snapshot(ops, message)
