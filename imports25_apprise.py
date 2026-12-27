"""Lidarr Cleaner notify.py and Importarr notify.py routing adapted to Books & Audio.
Apprise parses allowlisted service URLs in-process. The local transports then
send with host checks, TLS and redirect controls. No scripts, config URLs,
attachments, remote includes, per-URL options or custom plugin paths.
"""

import re

PATTERNS = {
    "discord": r"[0-9]{6,24}/[A-Za-z0-9_-]{20,220}",
    "tgram": r"[0-9]{4,24}:[A-Za-z0-9_-]{15,100}/-?[0-9]{1,20}",
    "ntfy": r"[A-Za-z0-9_-]{1,64}",
    "ntfys": r"[A-Za-z0-9.-]{1,253}/[A-Za-z0-9_-]{1,64}",
    "gotifys": r"[A-Za-z0-9.-]{1,253}/[A-Za-z0-9_-]{1,128}",
    "pover": r"[A-Za-z0-9]{30}@[A-Za-z0-9]{30}",
    "slack": r"T[A-Za-z0-9]{6,24}/[AB][A-Za-z0-9]{6,24}/[A-Za-z0-9_-]{15,100}",
}
ERROR = "Lokale Apprise-Dienstadresse oder Hostfreigabe prüfen."


def channel(url):
    from notify24 import configure

    scheme, sep, rest = url.partition("://")
    if scheme not in PATTERNS or not sep or not re.fullmatch(PATTERNS[scheme], rest):
        raise ValueError(ERROR)
    try:
        import apprise

        obj = apprise.Apprise()
        if not obj.add(url) or len(obj) != 1:
            raise ValueError()
        plugin = obj[0]
        if scheme == "discord":
            kind, endpoint, data = (
                "discord",
                f"https://discord.com/api/webhooks/{plugin.webhook_id}/{plugin.webhook_token}",
                {},
            )
        elif scheme == "tgram":
            target = plugin.targets[0]
            if isinstance(target, (tuple, list)):
                target = target[0]
            kind, endpoint, data = "telegram", "", dict(token=plugin.bot_token, chat=str(target))
        elif scheme in ("ntfy", "ntfys"):
            host = "ntfy.sh" if scheme == "ntfy" else plugin.host
            kind, endpoint, data = "ntfy", "https://" + host, dict(topics=plugin.topics[0])
        elif scheme == "gotifys":
            kind, endpoint, data = "gotify", "https://" + plugin.host, dict(token=plugin.token)
        elif scheme == "slack":
            endpoint = "https://hooks.slack.com/services/" + "/".join(
                (plugin.token_a, plugin.token_b, plugin.token_c)
            )
            kind, data = "webhook", dict(template='{"text":"{message}"}')
        else:
            kind, endpoint, data = "pushover", "", dict(user=plugin.user_key, token=plugin.token)
        return configure(dict(id="local", kind=kind, endpoint=endpoint, options=data), {}, [])
    except Exception:
        raise ValueError(ERROR) from None


def channels(urls):
    from notify24 import _as_list

    values = _as_list(urls)
    if not 1 <= len(values) <= 12 or len(set(values)) != len(values):
        raise ValueError("Ein bis zwölf verschiedene Apprise-Ziele angeben.")
    return [channel(item) for item in values]
