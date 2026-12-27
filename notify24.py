"""Cleanuparr notification providers ported in-process. See IMPORTS24.md.

The Operations store encrypts the complete setting. The GUI receives public
switches only. Sensitive parameters are never echoed even on validation errors.
"""

import json
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import quote, urlsplit

import requests

TITLE = "Books & Audio"
FIXED = {
    "pushover": "https://api.pushover.net/1/messages.json",
    "notifiarr": "https://notifiarr.com/api/v1/notification/passthrough/",
    "telegram": "https://api.telegram.org",
}
# The same schema is used for validation and to generate the editor.
# Password controls are write-only. A blank entry leaves a saved value untouched.
FIELDS = {
    "ntfy": (
        "ntfy",
        [
            ("topics", "Themen, mit Komma trennen (optional für eine Ziel-URL mit Thema)"),
            (
                "auth",
                "Anmeldung",
                {"none": "Keine", "token": "Zugriffstoken", "basic": "Benutzer und Passwort"},
            ),
            ("username", "Benutzer"),
            ("password", "Passwort"),
            ("token", "Zugriffstoken"),
            ("priority", "Priorität", 1, 5, 3),
            ("tags", "Tags, mit Komma trennen"),
        ],
    ),
    "discord": ("Discord", [("username", "Absendername"), ("avatar", "Avatar-URL"), ("image", "Bild-URL")]),
    "apprise": (
        "Apprise",
        [
            (
                "mode",
                "Betriebsart",
                {
                    "direct": "Vollständiger API-Endpunkt",
                    "key": "API mit Konfigurationsschlüssel",
                    "urls": "API mit Dienst-URLs im Auftrag",
                    "native": "Lokal in Books & Audio",
                },
            ),
            ("key", "Konfigurationsschlüssel"),
            ("urls", "Dienst-URLs, mit Komma trennen"),
            ("tags", "Zielgruppen (Tags)"),
            ("token", "Bearer-Token"),
            ("image", "Bild-URL"),
        ],
    ),
    "email": (
        "E-Mail",
        [
            ("port", "SMTP-Port", 1, 65535, 587),
            (
                "tls",
                "Transportschutz",
                {
                    "starttls": "STARTTLS erforderlich",
                    "ssl": "TLS ab Verbindung",
                    "none": "Lokales Relay ohne Anmeldung",
                },
            ),
            ("username", "SMTP-Benutzer"),
            ("password", "SMTP-Passwort"),
            ("sender", "Absenderadresse"),
            ("to", "Empfängeradressen, mit Komma trennen"),
        ],
    ),
    "gotify": (
        "Gotify",
        [("token", "Anwendungstoken"), ("priority", "Priorität", 0, 10, 5), ("image", "Bild-URL")],
    ),
    "notifiarr": (
        "Notifiarr",
        [("token", "API-Schlüssel"), ("channel", "Discord-Kanalnummer"), ("image", "Bild-URL")],
    ),
    "pushover": (
        "Pushover",
        [
            ("token", "Anwendungsschlüssel"),
            ("user", "Benutzerkennung"),
            ("devices", "Geräte, mit Komma trennen"),
            ("priority", "Priorität", -2, 2, 0),
            ("retry", "Wiederholung bei Notfall in Sekunden", 30, 10800, 60),
            ("expire", "Ablaufzeit bei Notfall in Sekunden", 30, 10800, 3600),
            ("sound", "Ton"),
            ("tags", "Tags"),
        ],
    ),
    "telegram": (
        "Telegram",
        [
            ("token", "Bot-Token"),
            ("chat", "Chat-ID oder @Kanal"),
            ("topic", "Themenkennung (optional)"),
            ("silent", "Stille Zustellung", False),
            ("image", "Bild-URL"),
        ],
    ),
    "webhook": (
        "Eigener Webhook",
        [
            ("method", "Methode", {"POST": "POST", "PUT": "PUT"}),
            ("headers", "Zusätzliche Kopfzeilen als JSON-Objekt"),
            ("template", "Inhalt als JSON mit {title}, {message} oder {image} in Zeichenketten"),
            ("image", "Bild-URL"),
        ],
    ),
}
from care26_events import CHANNELS as POSTER_CHANNELS, clean as approved_poster

for _channel in POSTER_CHANNELS:
    FIELDS[_channel][1].append(("poster","Öffentliche Albumcover und Film- oder Serienposter aus Arr-Ereignissen an diesen Kanal übermitteln",False))
# Stable ID names for saved data. Never make the client decide what is a secret.
MAX = 4096


def schema():
    return {
        k: dict(
            name=name,
            fields=rows,
            target=k not in FIXED,
            defaults={f[0]: next(iter(f[2])) for f in rows if len(f) == 3 and isinstance(f[2], dict)},
        )
        for k, (name, rows) in FIELDS.items()
    }


def public(ch):
    view = {k: ch[k] for k in ("id", "kind", "levels")}
    view["enabled"] = ch.get("enabled", True)
    fields = ch.get("options", {})
    view["options"] = {f[0]: fields[f[0]] for f in FIELDS[ch["kind"]][1] if len(f) > 2 and f[0] in fields}
    view["saved"] = [f[0] for f in FIELDS[ch["kind"]][1] if len(f) == 2 and fields.get(f[0])]
    if ch.get("secret") and ch["kind"] == "ntfy" and not fields:
        view["options"]["auth"] = "token"
    return view


def _as_list(value):
    """Lidarr Cleaner notify.py _as_list."""
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = str(value or "").replace(",", "\n").splitlines()
    return [str(i).strip() for i in items if str(i).strip()]


def host_allowed(hostname):
    names = {
        s.strip().lower()
        for s in os.environ.get("BA22_NOTIFY_HOSTS", "ntfy.sh,discord.com").split(",")
        if s.strip()
    }
    if not hostname or hostname.lower() not in names:
        raise ValueError("Ziel über BA22_NOTIFY_HOSTS freigeben")


def text(s):
    if not isinstance(s, str) or len(s) > MAX or not s.isprintable():
        raise ValueError("Ungültiger Wert für Meldungskanal")
    return s.strip()


def address(kind, s):
    if kind == "email":
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,253}", s):
            raise ValueError("SMTP-Host ohne Port angeben")
        host_allowed(s)
        return
    try:
        parsed = urlsplit(s)
        port = parsed.port
    except ValueError:
        raise ValueError("Zieladresse ungültig") from None
    if (
        parsed.scheme not in ("http", "https")
        or parsed.username is not None
        or parsed.password is not None
        or "\\" in s
        or parsed.fragment
        or port == 0
        or len(s) > 1024
        or any(c.isspace() for c in s)
        or (kind in ("gotify",) and parsed.query)
    ):
        raise ValueError("Zieladresse ungültig")
    host_allowed(parsed.hostname)
    if kind in FIXED and FIXED[kind] != s:
        raise ValueError("Unzulässiges Dienstziel")
    if kind == "discord" and (
        parsed.hostname != "discord.com" or not parsed.path.startswith("/api/webhooks/")
    ):
        raise ValueError("Discord-Webhook ungültig")
    if parsed.scheme != "https" and parsed.hostname in ("ntfy.sh", "discord.com"):
        raise ValueError("HTTPS erforderlich")


def _object(raw):
    try:
        output = json.loads(raw or "{}", parse_constant=lambda _: None)
        if not isinstance(output, dict):
            raise ValueError()
        return output
    except (ValueError, RecursionError):
        raise ValueError("Inhalt und Kopfzeilen jeweils als JSON-Objekt eingeben") from None


def _headers(raw):
    data = _object(raw)
    if len(data) > 16:
        raise ValueError("Höchstens 16 eigene Kopfzeilen")
    for k, v in data.items():
        if (
            not re.fullmatch("[a-zA-Z0-9_-]{1,80}", k)
            or k.lower()
            in (
                "host",
                "content-length",
                "content-type",
                "transfer-encoding",
                "connection",
                "upgrade",
                "trailer",
                "expect",
                "te",
                "proxy-authorization",
                "proxy-connection",
            )
            or not isinstance(v, str)
            or not v.isascii()
            or not text(v)
            or v != v.strip()
        ):
            raise ValueError("Unzulässige Kopfzeile")
    return data


def _fields(kind, fields, old):
    schema = FIELDS[kind][1]
    if not isinstance(fields, dict) or not fields.keys() <= {f[0] for f in schema}:
        raise ValueError("Unbekannte Kanaleinstellung")
    opts = {}
    for k, _, *limits in schema:
        v = fields.get(k, old.get(k))
        if not limits:
            opts[k] = text(fields.get(k, "") or old.get(k, ""))
            continue
        if v is None:
            v = next(iter(limits[0])) if isinstance(limits[0], dict) else limits[-1]
        if (
            len(limits) == 3
            and type(v) is int
            and limits[0] <= v <= limits[1]
            or isinstance(limits[0], dict)
            and isinstance(v, str)
            and v in limits[0]
            or type(limits[0]) is bool
            and type(v) is bool
        ):
            opts[k] = v
        else:
            raise ValueError("Auswahl oder Grenzwert des Kanals prüfen")
    return opts


def configure(ch, previous, levels):
    k = ch["kind"]
    if (
        k not in FIELDS
        or type(ch.get("enabled", True)) is not bool
        or type(ch.get("reset", False)) is not bool
    ):
        raise ValueError("Kanal ungültig")
    matching = previous.get("kind") == k
    endpoint = FIXED.get(k) or text(
        ch.get("endpoint") or (previous.get("endpoint", "") if matching else "")
    )
    local = k=="apprise" and ch.get("options",{}).get("mode")=="native"
    if local:
        endpoint=""
    else:
        address(k, endpoint)
    stored = matching and endpoint == previous["endpoint"] and not ch.get("reset")
    original = previous.get("options", {}) if stored else {}
    opts = _fields(k, ch.get("options", {}), original)
    secret = text(ch.get("secret") or (previous.get("secret", "") if stored else ""))
    if k in ("ntfy", "apprise") and secret and not opts["token"]:
        if k == "ntfy" and "auth" not in ch.get("options", {}):
            opts["auth"] = "token"
        opts["token"] = secret
        secret = ""
    if k == "email" and original and (opts["port"], opts["tls"]) != (original["port"], original["tls"]):
        # Never forward an old password to a newly selected service.
        opts["password"] = text(ch.get("options", {}).get("password", ""))
    if k in ("email", "ntfy") and opts["username"] != original.get("username"):
        opts["password"] = text(ch.get("options", {}).get("password", ""))
    for field in ("avatar", "image"):
        if opts.get(field):
            u = urlsplit(opts[field])
            if (
                u.scheme != "https"
                or not u.hostname
                or u.username is not None
                or "\\" in opts[field]
                or u.query
                or u.fragment
            ):
                raise ValueError("Öffentliche HTTPS-Bildadresse ohne Zugangsdaten wählen")
    required = {
        "email": ["sender", "to"],
        "gotify": ["token"],
        "notifiarr": ["token", "channel"],
        "telegram": ["token", "chat"],
        "pushover": ["token", "user"],
    }.get(k, [])
    if k == "ntfy":
        required = {"none": [], "token": ["token"], "basic": ["username", "password"]}[opts["auth"]]
        topics = _as_list(opts["topics"])
        if len(topics) > 8 or any(not re.fullmatch("[A-Za-z0-9_-]{1,64}", t) for t in topics):
            raise ValueError("Höchstens acht einfache Themenbezeichnungen")
        if not topics and not urlsplit(endpoint).path.strip("/"):
            raise ValueError("Ein ntfy-Thema angeben")
        if topics and urlsplit(endpoint).query:
            raise ValueError("Bei separaten Themen die Serveradresse ohne Parameter angeben")
    if k=="apprise" and opts["mode"]=="native":
        from imports25_apprise import channels
        if not local or any(opts[name] for name in ("token","key","image","tags")):
            raise ValueError("Bei lokaler Ausführung nur Dienst-URLs angeben.")
        channels(opts["urls"])
    elif k == "apprise" and opts["mode"] != "direct":
        required = [opts["mode"]]
        if urlsplit(endpoint).query:
            raise ValueError("Bei Betriebsart mit Schlüssel oder Dienst-URLs nur die Serveradresse angeben")
        if opts["mode"] == "urls":
            urls = _as_list(opts["urls"])
            if (
                not endpoint.startswith("https://")
                or not 1 <= len(urls) <= 12
                or any(not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://.+", u) for u in urls)
            ):
                raise ValueError("Bis zu zwölf Dienst-URLs und vertrauenswürdige HTTPS-API angeben")
    if any(not opts[key] for key in required):
        raise ValueError("Erforderliche Zugangsdaten oder Empfänger fehlen")
    if k == "email":
        recipients = _as_list(opts["to"])
        if not 1 <= len(recipients) <= 20 or any(
            not re.fullmatch(r"[^ @<>,]+@[^ @<>,]+", v) for v in [opts["sender"], *recipients]
        ):
            raise ValueError("Einfache E-Mail-Adressen verwenden")
        if bool(opts["password"]) != bool(opts["username"]) or (opts["tls"] == "none" and opts["username"]):
            raise ValueError("SMTP-Anmeldung erfordert TLS, Benutzer und Passwort")
    if k == "notifiarr" and (
        not re.fullmatch(r"[0-9]{1,20}", opts["channel"])
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", opts["token"])
    ):
        raise ValueError("Notifiarr-Schlüssel und Kanalnummer prüfen")
    if k == "telegram" and (
        not re.fullmatch(r"[0-9]+:[\w-]+", opts["token"])
        or not re.fullmatch(r"(?:-?[0-9]{1,20}|@[\w]{3,})", opts["chat"])
        or opts["topic"]
        and not re.fullmatch(r"[1-9][0-9]{0,15}", opts["topic"])
    ):
        raise ValueError("Bot-Token, Chat und Thema prüfen")
    if k == "webhook":
        _headers(opts["headers"])
        _object(opts["template"])
    return dict(
        id=ch["id"],
        kind=k,
        enabled=ch.get("enabled", True),
        endpoint=endpoint,
        secret=secret,
        levels=levels,
        options=opts,
    )


def _template(data, body, image, depth=0):
    if depth > 8:
        raise ValueError("Vorlage zu tief geschachtelt")
    if isinstance(data, dict):
        return {k: _template(v, body, image, depth + 1) for k, v in data.items()}
    if isinstance(data, list):
        return [_template(v, body, image, depth + 1) for v in data]
    if isinstance(data, str):
        return re.sub(
            r"\{(title|message|image)\}",
            lambda m: {"title": TITLE, "message": body, "image": image}[m[1]],
            data,
        )
    return data


def _mail(server, opts, body):
    message = EmailMessage()
    message["Subject"] = TITLE
    message["From"] = opts["sender"]
    recipients = _as_list(opts["to"])
    message["To"] = ", ".join(recipients)
    message.set_content(body)
    if approved_poster(opts.get('image')):
        from html import escape
        image=escape(opts['image'],quote=True)
        message.add_alternative(f'<p>{escape(body)}</p><p><img src="{image}" alt=""></p>',subtype='html')
    tls = ssl.create_default_context()
    conn = (
        smtplib.SMTP_SSL(server, opts["port"], timeout=6, context=tls)
        if opts["tls"] == "ssl"
        else smtplib.SMTP(server, opts["port"], timeout=6)
    )
    with conn as smtp:
        if opts["tls"] == "starttls":
            smtp.starttls(context=tls)
        if opts["username"]:
            smtp.login(opts["username"], opts["password"])
        return not smtp.send_message(message, from_addr=opts["sender"], to_addrs=recipients)


def _ntfy_buttons(direct, links):
    actions = []
    if direct:
        for action,label in (("accept","Importieren"),("reject","Ablehnen")):
            if action in direct["tokens"]:
                actions.append(dict(action="http",label=label,url=direct["base"]+"/api/import-decision/ntfy",
                       method="POST",headers={"X-BA-Decision":direct["tokens"][action]}))
        # ntfy accepts three buttons. Keep one link to the authenticated GUI.
        if links:
            actions.append(dict(action="view",label="Ansehen",url=next(iter(links.values()))))
    elif links:
        actions=[dict(action="view",label=k,url=v) for k,v in links.items()]
    return actions


def _discord_recipient(session, ch, direct):
    # Check that interactive components belong to the intended Discord app.
    with session.get(ch["endpoint"],timeout=(3,5),allow_redirects=False,stream=True) as response:
        if response.status_code!=200:
            return False
        info=response.json()
        return info.get("application_id")==direct["app"] and info.get("channel_id")==direct["channel"]


def http_requests(ch, body, links=None, *,direct=None):
    """Build requests from trusted settings. Never interpret a notification as a template."""
    opts = ch["options"]
    url = ch["endpoint"]
    k = ch["kind"]
    image = opts.get("image")
    data = dict(title=TITLE, body=body)
    method = "POST"
    headers = {}
    if ch.get("secret"):
        headers["Authorization"] = "Bearer " + ch["secret"]
    if k == "ntfy":
        topics = list(dict.fromkeys(_as_list(opts["topics"])))
        if opts["auth"] == "token":
            headers["Authorization"] = "Bearer " + opts["token"]
        auth = (opts["username"], opts["password"]) if opts["auth"] == "basic" else None
        buttons = _ntfy_buttons(direct,links)
        if not topics:
            if buttons:
                headers["Actions"]="; ".join(action["action"]+", "+action["label"]+", "+action["url"]
                    +(", method=POST, headers.X-BA-Decision="+action["headers"]["X-BA-Decision"] if action["action"]=="http" else "")
                    for action in buttons)
            headers["Priority"] = str(opts["priority"])
            if opts["tags"]:
                headers["Tags"] = opts["tags"]
            yield method, url, dict(auth=auth, headers=headers, data=body.encode("utf-8"))
            return
        for topic in topics:
            yield (
                method,
                url,
                dict(
                    auth=auth,
                    headers=headers,
                    json=dict(
                        title=TITLE,
                        message=body,
                        **({"actions":buttons} if buttons else {}),
                        priority=opts["priority"],
                        topic=topic,
                        tags=_as_list(opts["tags"]),
                    ),
                ),
            )
        return
    if k == "discord":
        data = dict(content=body, allowed_mentions=dict(parse=[]))
        if direct:
            url+="?with_components=true&wait=true"
            data["components"]=[dict(type=1,components=[
                dict(type=2,style=style,label=label,custom_id=direct["tokens"][k])
                for k,style,label in (("accept",3,"Importieren"),("reject",4,"Ablehnen")) if k in direct["tokens"]
            ])]
        if opts["avatar"]:
            data["avatar_url"] = opts["avatar"]
        if opts["username"]:
            data["username"] = opts["username"]
        if image:
            data["embeds"] = [dict(image=dict(url=image))]
        if links:
            data.setdefault("embeds",[{}])[0]["description"]=" • ".join(f"[{label}]({url})" for label,url in links.items())
    elif k == "apprise":
        if opts["token"]:
            headers["Authorization"] = "Bearer " + opts["token"]
        if opts["mode"] == "key":
            url = url.rstrip("/") + "/notify/" + quote(opts["key"], safe="")
        if opts["mode"] == "urls":
            url = url.rstrip("/") + "/notify/"
            data["urls"] = ",".join(_as_list(opts["urls"]))
        if opts["tags"]:
            data["tag"] = opts["tags"]
        if image:
            data["image_url"] = image
    elif k == "gotify":
        url = url.rstrip("/") + "/message"
        headers["X-Gotify-Key"] = opts["token"]
        data = dict(title=TITLE, message=body, priority=opts["priority"])
        if image:
            data["extras"] = {"client::notification": dict(bigImageUrl=image)}
    elif k == "notifiarr":
        url += opts["token"]
        discord = dict(
            color="28a745", text=dict(title=TITLE, description=body), ids=dict(channel=opts["channel"])
        )
        if image:
            discord["images"] = dict(image=image)
        data = dict(notification=dict(update=False, name=TITLE), discord=discord)
    elif k == "pushover":
        form = dict(
            token=opts["token"],
            user=opts["user"],
            message=body[:1024],
            title=TITLE,
            priority=opts["priority"],
        )
        for key, source in [("device", "devices"), ("tags", "tags"), ("sound", "sound")]:
            if opts[source]:
                form[key] = opts[source]
        if opts["priority"] == 2:
            form.update(retry=opts["retry"], expire=opts["expire"])
        yield method, url, dict(data=form, headers=headers)
        return
    elif k == "telegram":
        photo = image and len(body) <= 1024
        url += "/bot" + opts["token"] + ("/sendPhoto" if photo else "/sendMessage")
        data = dict(chat_id=opts["chat"], disable_notification=opts["silent"])
        if opts["topic"]:
            data["message_thread_id"] = int(opts["topic"])
        if photo:
            data.update(photo=image, caption=body)
        else:
            data.update(text=body + ("\n" + image if image else ""), disable_web_page_preview=not image)
    elif k == "webhook":
        method = opts["method"]
        headers.update(_headers(opts["headers"]))
        if opts["template"]:
            data = _template(_object(opts["template"]), body, image)
        elif image:
            data["image"] = image
    else:
        raise ValueError("Kein Versandweg")
    yield method, url, dict(headers=headers, json=data)


def send(ch, body, links=None, *, event_image=None,direct=None):
    if not ch.get("enabled", True):
        return False
    # Revalidate the host policy at delivery time, including pre-upgrade channels.
    cfg = configure(ch, {}, ch["levels"])
    opts = cfg["options"]
    poster=approved_poster(event_image) if opts.get("poster") else ""
    if poster:opts["image"]=poster
    if cfg["kind"]=="apprise" and opts["mode"]=="native":
        from imports25_apprise import channels
        results=[]
        for target in channels(opts["urls"]):
            try:
                if poster and target["kind"] in POSTER_CHANNELS:
                    target=dict(target,options=dict(target["options"],poster=True))
                    results.append(send(target,body,links,event_image=poster))
                else:results.append(send(target,body,links))
            except Exception:
                results.append(False)
        return all(results)
    if cfg["kind"] == "email":
        return _mail(cfg["endpoint"], opts, body)
    with requests.Session() as session:
        session.trust_env = False
        sent = True
        if direct and cfg["kind"]=="discord" and not _discord_recipient(session,cfg,direct):
            return False
        for method, url, kwargs in http_requests(cfg, body, links, direct=direct):
            with session.request(
                method, url, timeout=(3, 5), allow_redirects=False, stream=True, **kwargs
            ) as result:
                if not 200 <= result.status_code < 300:
                    sent = False
        return sent
