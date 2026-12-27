"""Trusted DAV I/O in the isolated worker only. No shell, config files or external web UI."""

import base64
import contextlib
import json
import re
from types import SimpleNamespace
from urllib.parse import quote, urljoin, urlsplit

import aiohttp
from vdirsyncer.storage import dav
from vdirsyncer.storage.google import GoogleCalendarStorage, GoogleContactsStorage
from yarl import URL

from . import Refused, child, require, sha, validate_url
from .original import GOOGLE_TOKEN_URL, build_collection_config


class Content:
    def __init__(self, data):
        self.data = data

    async def read(self):
        return self.data


async def _body(response, limit):
    require(response.headers.get("Content-Encoding", "identity").lower() == "identity")
    data = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        require(len(data) + len(chunk) <= limit, "Antwort überschreitet das Speicherlimit.")
        data.extend(chunk)
    return bytes(data)


@contextlib.asynccontextmanager
async def session():
    timeout = aiohttp.ClientTimeout(total=50, connect=10, sock_read=20)
    async with aiohttp.ClientSession(
        timeout=timeout,
        trust_env=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False,
        headers={"Accept-Encoding": "identity"},
    ) as http:
        yield http


async def google_token(http, account, fields):
    data = dict(fields, client_id=account["client_id"], client_secret=account["client_secret"])
    async with http.post(GOOGLE_TOKEN_URL, data=data, allow_redirects=False) as response:
        require(response.status == 200, "Google-Anmeldung fehlgeschlagen. OAuth-Freigabe prüfen.")
        return json.loads(await _body(response, 65536))


class Side:
    def __init__(self, http, account, service, base, auth, *, write=False):
        self.http = http
        self.kind = account["kind"]
        self.service = service
        self.base = validate_url(base, self.kind)
        self.auth = auth
        self.write = write
        self.collection = None
        self.creating = None
        self.storage_type = dav.CalDAVStorage if service == "calendar" else dav.CardDAVStorage
        self.discoverer = self.storage_type.discovery_class
        if self.kind == "google":
            self.discoverer = (
                GoogleCalendarStorage if service == "calendar" else GoogleContactsStorage
            ).discovery_class

    @classmethod
    async def connect(cls, http, account, service, *, write=False):
        cfg = build_collection_config(account["id"], account, service, {})
        require(cfg, "Für diese Kontoart ist keine DAV-Adresse konfiguriert.")
        if account["kind"] == "google":
            token = await google_token(
                http, account, {"grant_type": "refresh_token", "refresh_token": account["refresh_token"]}
            )
            auth = "Bearer " + token["access_token"]
            base = (
                GoogleCalendarStorage if service == "calendar" else GoogleContactsStorage
            ).session_class.url
        else:
            auth = "Basic " + base64.b64encode((cfg["username"] + ":" + cfg["password"]).encode()).decode(
                "ascii"
            )
            base = cfg["url"]
        return cls(http, account, service, base, auth, write=write)

    def store(self, url=None):
        target = validate_url(url or self.base, self.kind, self.base)
        store = self.storage_type(
            connector=self.http.connector,
            url=target,
            read_only=not self.write,
            no_delete=True,
            collection="selected",
        )

        async def send(method, path, **options):
            return await self.send(method, urljoin(store.session.url, path), **options)

        store.session.request = send
        return store

    async def send(self, method, url, headers=None, data=None):
        require(method in ("PROPFIND", "REPORT", "PUT", "MKCOL", "MKCALENDAR"))
        headers = dict(headers or {}, Authorization=self.auth)
        if method == "PUT":
            require(self.write and self.collection and child(self.collection, url, self.kind) == url)
            require(headers.get("If-None-Match") == "*" or strong(headers.get("If-Match")))
        elif method.startswith("MK"):
            require(self.write and self.creating == url and headers.get("If-None-Match") == "*")
        for _ in range(4):
            validate_url(url, self.kind, self.base)
            async with self.http.request(
                method, url, data=data, headers=headers, allow_redirects=False
            ) as response:
                if (
                    response.status in (301, 302, 307, 308)
                    and method == "PROPFIND"
                    and self.collection is None
                ):
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status in (401, 403):
                    raise Refused("DAV-Zugang oder Berechtigung prüfen.")
                if response.status in (409, 412):
                    raise Refused("Ziel hat sich geändert. Vorschau erneut erstellen.")
                if response.status in (404, 405) and method == "PROPFIND":
                    raise dav.InvalidXMLResponse("DAV collection discovery unavailable")
                require(
                    response.status
                    in (
                        (200, 201, 204) if method == "PUT" else (201,) if method.startswith("MK") else (207,)
                    ),
                    "Unerwartete DAV-Antwort. Zugang und Serverprotokoll prüfen.",
                )
                body = await _body(response, 12 * 1024 * 1024)
                require(
                    not re.search(rb"<!\s*(?:DOCTYPE|ENTITY)|\x00", body, re.IGNORECASE),
                    "Unsichere DAV-Antwort.",
                )
                if method == "PROPFIND" and self.collection and headers.get("Depth") == "1":
                    from xml.etree import ElementTree

                    doc = ElementTree.fromstring(body)
                    require(doc.tag == "{DAV:}multistatus", "Ungültige DAV-Liste.")
                    count = 0
                    for row in doc.findall("{DAV:}response"):
                        href = row.findtext("{DAV:}href")
                        require(href, "Unvollständige DAV-Liste.")
                        if urlsplit(urljoin(url, href)).path.rstrip("/") == urlsplit(url).path.rstrip("/"):
                            continue
                        child(self.collection, href, self.kind)
                        count += 1
                    self.expected_items = count
                return SimpleNamespace(
                    status=response.status, headers=response.headers, url=URL(url), content=Content(body)
                )
        raise Refused("Zu viele DAV-Weiterleitungen.")

    async def discover(self):
        discover = self.discoverer(self.store().session, {})
        found = {}
        async for record in discover.discover():
            url = validate_url(record["url"], self.kind, self.base).rstrip("/") + "/"
            require(len(found) < 128, "Maximal 128 Sammlungen je Konto und Dienst.")
            text = record["collection"]
            try:
                text = await self.store(url).get_meta("displayname") or text
            except dav.InvalidXMLResponse:
                pass
            require(isinstance(text, str) and text)
            found[sha([self.service, url])[:24]] = {"url": url, "label": text[:180]}
        return found

    async def create(self, name):
        require(self.kind != "google" and self.write, "Google-Sammlungen zuerst bei Google anlegen.")
        discover = self.discoverer(self.store().session, {})
        home = validate_url(await discover.find_home(), self.kind, self.base)
        url = child(home, quote(name, safe=""), self.kind)
        self.creating = url
        # CardDAV extended MKCOL and CalDAV MKCALENDAR. No collection overwrite.
        method = "MKCALENDAR" if self.service == "calendar" else "MKCOL"
        kind = "calendar" if self.service == "calendar" else "addressbook"
        ns = "urn:ietf:params:xml:ns:" + ("caldav" if kind == "calendar" else "carddav")
        from xml.sax.saxutils import escape

        root = "d:mkcol" if kind == "addressbook" else "s:mkcalendar"
        resource = (
            "<d:resourcetype><d:collection/><s:addressbook/></d:resourcetype>"
            if kind == "addressbook"
            else ""
        )
        body = (
            f'<{root} xmlns:d="DAV:" xmlns:s="{ns}"><d:set><d:prop>{resource}'
            f"<d:displayname>{escape(name)}</d:displayname></d:prop></d:set></{root}>"
        ).encode()
        await self.send(
            method,
            url,
            headers={"If-None-Match": "*", "Content-Type": "application/xml; charset=utf-8"},
            data=body,
        )

    def select(self, url):
        self.collection = validate_url(url, self.kind, self.base)
        return self.store(self.collection)


def strong(etag):
    return isinstance(etag, str) and re.fullmatch(r'"[^"\r\n]{1,512}"', etag)
