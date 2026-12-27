"""Books & Audio's private, constrained CardAndCalSyncer adapter."""

import hashlib
import json
import os
import re
from urllib.parse import unquote, urlsplit


class Refused(ValueError):
    """Fixed local messages. Remote error bodies must never cross the API."""


def require(flag, reason="Eingaben für den Abgleich prüfen."):
    if not flag:
        raise Refused(reason)


def sha(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_url(url, kind, base=None):
    """Only allow host-approved HTTPS. Never forward a password to another account's host."""
    require(isinstance(url, str) and 1 <= len(url) <= 2048 and not re.search(r"[\x00-\x20\\\x7f?#]", url))
    parts = urlsplit(url)
    host = parts.hostname or ""
    require(
        parts.scheme == "https"
        and re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]", host)
        and parts.username is None
        and parts.password is None
        and parts.port in (None, 443)
        and parts.netloc.lower() in (host, host + ":443")
        and ".." not in host
    )
    path = unquote(parts.path, errors="strict")
    require(
        not path.startswith("//")
        and not re.search(r"[\x00-\x1f\\\x7f]|%(?:2f|5c|2e|25)", path, re.IGNORECASE)
        and all(part not in (".", "..") for part in path.split("/"))
    )
    if kind == "google":
        require(host in ("www.googleapis.com", "apidata.googleusercontent.com"))
    elif kind == "icloud":
        require(re.fullmatch(r"(?:p\d{1,4}-)?(?:caldav|contacts|carddav)\.icloud\.com", host))
    else:
        require(kind == "caldav")
    if kind != "google":
        allowed = {s.strip().lower() for s in os.getenv("BA_DAV26_HOSTS", "").split(",") if s.strip()}
        require(
            host in allowed or (kind == "icloud" and "*.icloud.com" in allowed),
            "HTTPS-Host in BA_DAV26_HOSTS auf dem Server freigeben.",
        )
    if base and kind != "icloud":
        require(host == urlsplit(base).hostname, "DAV-Host hat sich geändert. Zugang separat prüfen.")
    return url


def child(base, href, kind):
    """An object must be a direct child of the selected collection."""
    from urllib.parse import urljoin

    url = validate_url(urljoin(base.rstrip("/") + "/", href), kind, base)
    parts = urlsplit(url)
    path = unquote(parts.path)
    require(
        parts.hostname == urlsplit(base).hostname
        and path.rpartition("/")[0] == unquote(urlsplit(base).path.rstrip("/"))
        and path.rpartition("/")[2],
        "Objekt liegt außerhalb der gewählten Sammlung.",
    )
    return url
