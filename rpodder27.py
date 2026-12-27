"""rPodder account and gPodder event connector.

Contract checked against thekoma/rpodder e51f0bb5d1, docs/src/api and
crates/rpodder-server/src/routes/episodes.rs. The server cursor represents
receipt time, with one minute of overlap. Never derive it from a play time.
Only write() sends a change. The coordinator controls explicit permissions,
episode matching, the durable journal, and recovery after an uncertain POST.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import quote

import requests

from pinepods_client import _private_host, _url, action_epoch

DEVICE = "books-audio"
_UNSET = object()


class RPodderError(ValueError):
    """Only fixed messages may reach the GUI, including on transport errors."""


def _origin(value):
    try:
        address = _url(value)
        if (address.username is not None or address.port == 0
                or address.path not in ("", "/") or any(c in value for c in "?#%")
                or len(value) > 512 or address.netloc.endswith(":")):
            raise ValueError()
        if address.scheme == "http" and not _private_host(address.hostname):
            raise ValueError()
        return value.rstrip("/")
    except ValueError:
        raise RPodderError("rPodder-Serveradresse prüfen. Externe Zugriffe erfordern HTTPS.") from None


def _url_id(value):
    # Private subscription URLs (including access keys) must never be shown
    # or put in reports. Comparison is exact, with no URL rewriting.
    _url(value)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _reject_redirect(response, **_):
    # Even with allow_redirects=False, requests normally consumes the entire
    # redirect body to prepare Response.next. Avoid buffering that body.
    if 300 <= response.status_code < 400:
        response.close()
        raise RPodderError("Die rPodder-Adresse darf nicht weiterleiten.")


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError()
    return data


def _actions(rows):
    actions = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("action") not in ("play", "new", "download", "delete"):
            raise ValueError()
        when = row.get("timestamp")
        if type(when) is not int and not (
            isinstance(when, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z?", when)
        ):
            raise ValueError()
        # A missing play position or duration is unknown, never a reset.
        position, total = row.get("position"), row.get("total")
        for value in (position, total):
            if value is not None and (type(value) is not int or not 0 <= value <= 2_147_483_647):
                raise ValueError()
        event = dict(feed=_url_id(row.get("podcast")), episode=_url_id(row.get("episode")),
                     action=row["action"], position=position, total=total,
                     timestamp=action_epoch(when), own=row.get("device") == DEVICE)
        token = tuple(event.values())
        if token not in seen:
            seen.add(token)
            actions.append(event)
    return actions


def _wire(action):
    """Build a single progress marker, never forward arbitrary upstream data."""
    try:
        if (not isinstance(action, dict)
                or set(action) - {"podcast", "episode", "timestamp", "action", "position", "total", "device"}
                or action.get("action") not in ("play", "new")
                or action.get("device", DEVICE) != DEVICE
                or type(action.get("timestamp")) is not int or action["timestamp"] <= 0):
            raise ValueError()
        out = dict(podcast=action["podcast"], episode=action["episode"], device=DEVICE,
                   action=action["action"], timestamp=action_epoch(action))
        for field in ("podcast", "episode"):
            # rPodder normalizes trailing slashes, IDNA, default ports and
            # dot components. Never write a URL that would silently change.
            value = out[field]
            parsed = _url(value)
            if (not value.isascii() or not value.startswith(parsed.scheme + "://") or not parsed.path
                    or parsed.path != "/" and parsed.path.endswith("/")
                    or parsed.netloc != parsed.netloc.lower()
                    or (parsed.scheme, parsed.port) in (("http", 80), ("https", 443))
                    or any(p.lower().replace("%2e", ".") in (".", "..") for p in parsed.path.split("/"))
                    or "#" in value or any(c in value for c in '<>"')
                    or any(c in parsed.path for c in "`{}")
                    or "'" in parsed.query):
                raise ValueError()
        # A "new" marker carries neither a position nor a made-up duration.
        if action["action"] == "play":
            position, total = action["position"], action["total"]
            if (type(position) is not int or type(total) is not int
                    or not 1 <= total <= 2_147_483_647 or not 0 <= position <= total):
                raise ValueError()
            out.update(position=position, total=total)
        return out
    except (KeyError, ValueError, OverflowError):
        raise RPodderError("rPodder-Hörstand oder Folgenadresse ungültig.") from None


class RPodderClient:
    MAX_BODY = 4 * 1024 * 1024
    MAX_ROWS = 10_000
    # A valid UTC timestamp in year 9999 obtains a cursor without querying
    # old listening history. An out-of-range timestamp means "all" upstream.
    _FIRST = 253_402_300_799

    def __init__(self, base_url, username="", password=""):
        self._base = _origin(base_url)
        self._auth = None
        self._username = None
        if username != "" or password != "":
            if (not isinstance(username, str) or not 1 <= len(username) <= 255
                    or username.strip() != username or not username.isprintable()
                    or username in (".", "..") or any(c in username for c in ":/\\")
                    or not isinstance(password, str) or not 1 <= len(password) <= 4096
                    or not password.isprintable()):
                raise RPodderError("rPodder-Benutzername und Passwort prüfen.")
            # rPodder reads the Basic credentials as UTF-8 rather than Latin-1.
            raw = (username + ":" + password).encode("utf-8")
            self._auth = "Basic " + base64.b64encode(raw).decode("ascii")
            self._username = username
        self._session = requests.Session()
        self._session.trust_env = False
        self._session.hooks["response"].append(_reject_redirect)
        self._session.headers.update({"Accept": "application/json", "Accept-Encoding": "identity"})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self._auth = self._username = None
        self._session.cookies.clear()
        self._session.close()

    def _request(self, path, *, params=None, public=False, payload=None):
        if not public and not self._auth:
            raise RPodderError("Für rPodder werden Benutzername und Passwort benötigt.")
        headers = {} if public else {"Authorization": self._auth}
        self._session.cookies.clear()
        try:
            method = "POST" if payload is not None else "GET"
            with self._session.request(method, self._base + path, params=params, json=payload,
                                       headers=headers, allow_redirects=False, verify=True,
                                       timeout=(4, 12), stream=True) as response:
                if response.status_code in (401, 403):
                    raise RPodderError("rPodder hat den Zugriff abgelehnt.")
                if response.status_code != 200:
                    raise RPodderError("rPodder-Anfrage fehlgeschlagen.")
                body = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    if len(body) + len(chunk) > self.MAX_BODY:
                        raise RPodderError("rPodder-Antwort zu groß. Der Abgleichstand bleibt erhalten.")
                    body.extend(chunk)
                return json.loads(body, object_pairs_hook=_unique_fields)
        except RPodderError:
            raise
        except requests.RequestException:
            raise RPodderError("rPodder-Verbindung fehlgeschlagen.") from None
        except (ValueError, RecursionError):
            raise RPodderError("Ungültige JSON-Antwort von rPodder.") from None

    def health(self):
        result = self._request("/health", public=True)
        if not isinstance(result, dict) or result.get("status") != "ok":
            raise RPodderError("rPodder meldet keinen gesunden Datenbankstatus.")
        return {"status": "ok"}

    def probe(self):
        """Check all account endpoints without reading or committing history."""
        snapshot = self.poll()
        return {key: snapshot[key] for key in ("devices", "subscriptions", "timestamp")}

    def _account(self):
        me = self._request("/api/2/me")
        if (not isinstance(me, dict) or me.get("is_active") is not True
                or not isinstance(me.get("username"), str)
                or me["username"].lower() != self._username.lower()):
            raise RPodderError("Das aktive rPodder-Konto stimmt nicht überein.")
        return quote(self._username, safe="") + ".json"

    def _subscriptions(self, name):
        # The account-wide simple API avoids auto-creating devices.
        urls = self._request("/subscriptions/" + name)
        try:
            if not isinstance(urls, list) or len(urls) > self.MAX_ROWS:
                raise ValueError()
            return sorted({_url_id(url) for url in urls})
        except ValueError:
            raise RPodderError("Unvollständige rPodder-Abonnements.") from None

    def _episodes(self, name, since, feed=None):
        params = {"since": self._FIRST if since is None else since, "aggregated": "false"}
        if feed is not None:
            params["podcast"] = feed
        result = self._request("/api/2/episodes/" + name, params=params)
        try:
            if not isinstance(result, dict):
                raise ValueError()
            stamp, rows = result.get("timestamp"), result.get("actions")
            if type(stamp) is not int or not (since or 1) <= stamp < self._FIRST:
                raise ValueError()
            if not isinstance(rows, list) or len(rows) > self.MAX_ROWS:
                raise ValueError()
            if since is None and rows:
                raise ValueError()
            return stamp, _actions(rows)
        except (ValueError, OverflowError):
            raise RPodderError("Unvollständige rPodder-Daten. Der Abgleichstand bleibt erhalten.") from None

    def poll(self, since=None):
        """Return a complete, validated observation for a single account.

        Persist timestamp only together with the accepted observations.
        Deduplicate repeated events across polls by the complete action fields.
        """
        if since is not None and (type(since) is not int or not 0 < since < self._FIRST):
            raise RPodderError("Ungültiger rPodder-Abgleichstand.")
        name = self._account()
        devices = self._request("/api/2/devices/" + name)
        if (not isinstance(devices, list) or len(devices) > self.MAX_ROWS
                or any(not isinstance(d, dict) or not isinstance(d.get("id"), str)
                       or not d["id"].strip() for d in devices)
                or len({d["id"] for d in devices}) != len(devices)):
            raise RPodderError("Unvollständige rPodder-Geräteliste.")
        feeds = self._subscriptions(name)
        stamp, actions = self._episodes(name, since)
        return dict(devices=len(devices), subscriptions=len(feeds), feeds=feeds,
                    timestamp=stamp, initial=since is None, actions=actions)

    def _current(self, name, feed, episode):
        # Download/delete may follow play. An aggregated request would hide
        # that play as well as any conflicting markers at the same second.
        try:
            source, item = _url_id(feed), _url_id(episode)
        except ValueError:
            raise RPodderError("Ungültige rPodder-Folgenadresse.") from None
        _, actions = self._episodes(name, 0, feed)
        matches = [a for a in actions if a["feed"] == source and a["episode"] == item
                   and a["action"] in ("play", "new")]
        if not matches:
            return None
        newest = max(a["timestamp"] for a in matches)
        latest = [a for a in matches if a["timestamp"] == newest]
        if len(latest) != 1:
            raise RPodderError("Gleichzeitige rPodder-Hörstände widersprechen sich.")
        return latest[0]

    def current(self, feed, episode):
        """Fetch current evidence without updating the incremental cursor."""
        return self._current(self._account(), feed, episode)

    def write(self, action, *, expected=_UNSET):
        """Write one authorized marker and verify the resulting personal state.

        rPodder creates the books-audio device on first upload. There is no
        automatic retry if the request or the subsequent readback fails.
        """
        row = _wire(action)
        wanted = _actions([row])[0]
        name = self._account()
        if wanted["feed"] not in self._subscriptions(name):
            raise RPodderError("Das rPodder-Abonnement ist nicht mehr vorhanden.")
        prior = self._current(name, row["podcast"], row["episode"])
        if prior == wanted:
            return prior
        if ((expected is not _UNSET and prior != expected)
                or (prior and prior["timestamp"] >= row["timestamp"])):
            raise RPodderError("Der rPodder-Hörstand hat sich geändert. Bitte erneut prüfen.")
        try:
            receipt = self._request("/api/2/episodes/" + name, payload={"actions": [row]})
            if (not isinstance(receipt, dict) or type(receipt.get("timestamp")) is not int
                    or not 0 < receipt["timestamp"] < self._FIRST or receipt.get("update_urls") != []):
                raise RPodderError("Ungültige Empfangsbestätigung.")
            actual = self.current(row["podcast"], row["episode"])
            if actual != wanted:
                raise RPodderError("Abweichender Hörstand.")
            return actual
        except RPodderError:
            raise RPodderError("rPodder-Übertragung ungeklärt. Vor erneutem Senden prüfen.") from None
