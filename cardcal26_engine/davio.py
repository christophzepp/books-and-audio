"""Private task-only DAV backends. Configuration contains file paths, never tokens."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

import requests
from icalendar import Calendar

D = "{DAV:}"
C = "{urn:ietf:params:xml:ns:caldav}"
NS = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
QUERY = f'<c:calendar-query {NS}><d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VTODO"/></c:comp-filter></c:filter></c:calendar-query>'
SOURCE_PROPS = f"<d:propfind {NS}><d:prop><d:resourcetype/><d:displayname/><d:owner/><d:current-user-privilege-set/><c:supported-calendar-component-set/></d:prop></d:propfind>"


class SyncError(Exception):
    def __init__(self, code, status=None):
        # Only static, non-personal diagnostics are passed by this module.
        self.code = code if re.fullmatch(r"dav-[a-z0-9-]{1,60}", code) else "dav-error"
        super().__init__(self.code)
        self.status = status


class ConcurrentChange(SyncError):
    pass


@dataclass(frozen=True)
class Collection:
    key: str
    name: str
    url: str


@dataclass(frozen=True)
class Item:
    uid: str
    href: str
    etag: str
    ics: bytes


def component(raw):
    try:
        cal = Calendar.from_ical(raw)
        tasks = [part for part in cal.subcomponents if part.name == "VTODO"]
        if len(tasks) != 1 or any(part.name not in ("VTODO", "VTIMEZONE") for part in cal.subcomponents):
            raise SyncError("dav-object-not-single-vtodo")
        uid = tasks[0].get("UID")
        if not isinstance(uid, str) or not uid or any(ord(char) < 32 for char in uid):
            raise SyncError("dav-invalid-task-uid")
        return cal, tasks[0], str(uid)
    except SyncError:
        raise
    except Exception:
        raise SyncError("dav-invalid-ical") from None


def rekey(raw, old, new):
    cal, task, uid = component(raw)
    if uid != old:
        raise SyncError("dav-stored-uid-mismatch")
    if old == new:
        return raw
    task["UID"] = new
    return cal.to_ical()


def xmlroot(raw):
    if b"<!DOCTYPE" in raw.upper():
        raise SyncError("dav-xml-type")
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        raise SyncError("dav-xml-parse") from None


def responses(raw):
    root = xmlroot(raw)
    if root.tag != D + "multistatus":
        raise SyncError("dav-expected-multistatus")
    for row in root.findall(D + "response"):
        href = row.findtext(D + "href")
        if not href:
            raise SyncError("dav-missing-href")
        props = {}
        for ps in row.findall(D + "propstat"):
            status = (ps.findtext(D + "status") or "").split()
            if len(status) < 2:
                raise SyncError("dav-invalid-propstat")
            if status[1] == "200" and (p := ps.find(D + "prop")) is not None:
                props.update((el.tag, el) for el in p)
        yield href, props


def seg(value):
    value = str(value)
    if not value or value in (".", "..") or any(ch in value for ch in "/\\\x00"):
        raise SyncError("dav-invalid-path-segment")
    return quote(value, safe="-._~")


def strong_tag(tag):
    if not tag or not re.fullmatch(r'"[^"\r\n]+"', tag):
        raise SyncError("dav-missing-strong-etag")
    return tag


def secret(path):
    value = Path(path).read_text().rstrip("\r\n")
    if not value or "\n" in value or "\r" in value:
        raise SyncError("dav-credential-file")
    return value


class DAV:
    def __init__(self, cfg):
        self.base_url = cfg["url"].rstrip("/")
        loc = urlsplit(self.base_url)
        if (
            loc.scheme not in ("http", "https")
            or not loc.hostname
            or loc.username
            or loc.password
            or loc.query
            or loc.fragment
        ):
            raise SyncError("dav-invalid-origin")
        self.username = cfg["username"]
        self.password_file = cfg["password_file"]
        self.api_token_file = cfg.get("api_token_file")
        self.verify = cfg.get("ca_file") or True
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers["User-Agent"] = "Private-Nextcloud-Tasks/1.0"
        self._password = secret(self.password_file)
        self._token = secret(self.api_token_file) if self.api_token_file else None
        self._issued = {}
        self.allow_write = None

    def url(self, path):
        return self.base_url + "/" + path.lstrip("/")

    def resource(self, base, href, *, child=True):
        if not href or any(ord(ch) < 32 for ch in href) or "\\" in href:
            raise SyncError("dav-invalid-href")
        result = urljoin(base, href)
        dest, origin = urlsplit(result), urlsplit(self.base_url)
        if (dest.scheme, dest.netloc) != (origin.scheme, origin.netloc) or dest.query or dest.fragment:
            raise SyncError("dav-unexpected-origin")
        path = unquote(dest.path)
        if (
            re.search(r"%2f|%5c|%25", dest.path, re.I)
            or "\\" in path
            or any(p in (".", "..") for p in path.split("/"))
        ):
            raise SyncError("dav-ambiguous-path")
        if child:
            parent_path = unquote(urlsplit(base).path).rstrip("/") + "/"
            if (
                not path.startswith(parent_path)
                or "/" in path[len(parent_path) :].rstrip("/")
                or not path[len(parent_path) :].rstrip("/")
            ):
                raise SyncError("dav-outside-collection")
        return result

    def request(self, method, url, *, api=False, accept=(200,), **kwargs):
        self.resource(self.base_url + "/", url, child=False)
        if method not in ("GET", "PROPFIND", "REPORT", "OPTIONS"):
            if not self.allow_write or not self.allow_write(method):
                raise SyncError("dav-write-not-approved")
        headers = dict(kwargs.pop("headers", {}))
        if api:
            if not self._token:
                raise SyncError("dav-rest-token-missing")
            headers["Authorization"] = "Bearer " + self._token
            auth = None
        else:
            auth = (self.username, self._password)
        try:
            r = self.session.request(
                method,
                url,
                headers=headers,
                auth=auth,
                allow_redirects=False,
                timeout=(8, 60),
                verify=self.verify,
                **kwargs,
            )
        except requests.RequestException:
            raise SyncError("dav-connection") from None
        if r.status_code == 412 and 412 not in accept:
            raise ConcurrentChange("dav-precondition", 412)
        if r.status_code not in accept:
            raise SyncError("dav-http-" + method.lower(), r.status_code)
        return r

    def xml(self, method, url, body, depth, accept=(207,)):
        return self.request(
            method,
            url,
            headers={"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"},
            data=body.encode(),
            accept=accept,
        )

    def api(self, method, path, **kwargs):
        return self.request(method, self.url("api/v1/" + path), api=True, **kwargs)

    def issue(self, coll):
        self._issued[coll.key] = coll.url
        return coll

    def validate(self, coll):
        if self._issued.get(coll.key) != coll.url:
            raise SyncError("dav-unverified-collection")

    def items(self, coll):
        self.validate(coll)
        seen = {}
        for href, props in responses(self.xml("REPORT", coll.url, QUERY, 1).content):
            if self.resource(coll.url, href, child=False).rstrip("/") == coll.url.rstrip("/"):
                continue
            url = self.resource(coll.url, href)
            raw = props.get(C + "calendar-data")
            tag = props.get(D + "getetag")
            if raw is None or raw.text is None or tag is None:
                raise SyncError("dav-listing-missing-props")
            body = raw.text.encode()
            wire = component(body)[2]
            uid = wire
            if uid in seen:
                raise SyncError("dav-duplicate-list-uid")
            seen[uid] = Item(uid, url, strong_tag(tag.text), body)
        return seen

    def _read(self, coll, href):
        r = self.request("GET", self.resource(coll.url, href))
        wire = component(r.content)[2]
        uid = wire
        return Item(uid, href, strong_tag(r.headers.get("ETag")), r.content)

    def fresh(self, coll, previous):
        self.validate(coll)
        current = self._read(coll, previous.href)
        if current.uid != previous.uid or current.etag != previous.etag:
            raise ConcurrentChange("dav-changed-since-listing")
        return current

    def confirm_absent(self, coll, uid, href):
        """A missing row is insufficient. Verify exact object plus complete live list."""
        self.validate(coll)
        if not href:
            # Only for explicitly reviewed old Nextcloud deletions. The old
            # worker kept no href. Recheck both the conventional resource and
            # all UIDs, since UID and filename need not match.
            if not isinstance(self, Nextcloud):
                raise SyncError("dav-no-previous-href")
            href = seg(uid) + ".ics"
        url = self.resource(coll.url, href)
        if url.endswith("/"):
            raise SyncError("dav-not-a-task-resource")
        self.request("GET", url, accept=(404, 410))
        if uid in self.items(coll):
            raise ConcurrentChange("dav-uid-reappeared")

    def remove_task(self, coll, previous):
        current = self.fresh(coll, previous)
        url = self.resource(coll.url, current.href)
        if url.endswith("/") or current.ics.splitlines() != previous.ics.splitlines():
            raise ConcurrentChange("dav-delete-revision")
        if isinstance(self, Vikunja):
            self.confirm_revision(coll, current)
        self.request("DELETE", url, headers={"If-Match": strong_tag(current.etag)}, accept=(200, 204))
        self.confirm_absent(coll, current.uid, url)

    def put(self, coll, uid, ics, previous=None):
        self.validate(coll)
        if previous is not None and previous.uid != uid:
            raise SyncError("dav-refused-uid-change")
        wire = uid
        body = rekey(ics, uid, wire)
        filename = str(uuid.uuid5(uuid.NAMESPACE_URL, uid)) if not isinstance(self, Vikunja) else wire
        href = self.resource(coll.url, previous.href if previous else seg(filename) + ".ics")
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        if previous is None:
            headers["If-None-Match"] = "*"
        else:
            headers["If-Match"] = strong_tag(previous.etag)
            if isinstance(self, Vikunja):
                self.confirm_revision(coll, previous)
        self.request("PUT", href, data=body, headers=headers, accept=(200, 201, 204))
        result = self._read(coll, href)
        if result.uid != uid:
            raise SyncError("dav-server-changed-uid")
        return result


class Nextcloud(DAV):
    def discover(self):
        if not self.username:
            raise SyncError("dav-wrong-nextcloud-account")
        home = self.url("remote.php/dav/calendars/" + seg(self.username) + "/")
        ownerpath = urlsplit(
            self.url("remote.php/dav/principals/users/" + seg(self.username) + "/")
        ).path.rstrip("/")
        self._issued.clear()
        out = []
        for href, props in responses(self.xml("PROPFIND", home, SOURCE_PROPS, 1).content):
            kind = props.get(D + "resourcetype")
            if kind is None or kind.find(C + "calendar") is None or kind.find(D + "collection") is None:
                continue
            url = self.resource(home, href).rstrip("/") + "/"
            owner = props.get(D + "owner")
            owner_href = owner.findtext(D + "href") if owner is not None else None
            if not owner_href or unquote(
                urlsplit(self.resource(home, owner_href, child=False)).path
            ).rstrip("/") != unquote(ownerpath):
                continue
            types = props.get(C + "supported-calendar-component-set")
            if types is None or {p.get("name") for p in types.findall(C + "comp")} != {"VTODO"}:
                continue
            rights = props.get(D + "current-user-privilege-set")
            perms = (
                {p.tag for privilege in rights.findall(D + "privilege") for p in privilege}
                if rights is not None
                else set()
            )
            if not (perms & {D + "all", D + "write"}) and not {D + "write-content", D + "bind"} <= perms:
                continue
            name = props.get(D + "displayname")
            if name is None or not name.text:
                raise SyncError("dav-missing-list-name")
            key = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[1])
            out.append(self.issue(Collection(key, name.text, url)))
        return out


def marker(source):
    return "nextcloud-private-" + hashlib.sha256(source.key.encode()).hexdigest()[:32]


def private_members(data, account_id):
    people = data.get("members")
    if (
        data.get("ownerId") != account_id
        or data.get("role") != "owner"
        or not isinstance(people, list)
        or len(people) != 1
        or people[0].get("userId") != account_id
        or data.get("pending")
        or data.get("grants")
    ):
        raise SyncError("dav-additional-members")


def empty_list(payload, key):
    if key not in payload or (payload[key] is not None and payload[key] != []):
        raise SyncError("dav-sharing-active")


def rename_value(current, prior, desired):
    if prior and prior != desired and current not in (prior, desired):
        raise ConcurrentChange("dav-list-rename-conflict")
    return bool(prior and prior != desired and current != desired)


class OpenTodo(DAV):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.workspace = str(cfg["workspace_id"])

    def context(self):
        me = self.api("GET", "me").json()
        if (me.get("encryption") or {}).get("enabled") is not False:
            raise SyncError("dav-opentodo-encryption")
        account = me["user"]
        if account.get("email", "").casefold() != self.username.casefold():
            raise SyncError("dav-opentodo-account")
        user = account["id"]
        prefix = "workspaces/" + seg(self.workspace)
        space = self.api("GET", prefix).json()
        if (
            type(space.get("id")) not in (int, str)
            or str(space["id"]) != self.workspace
            or space.get("default") is not False
        ):
            raise SyncError("dav-opentodo-workspace")
        private_members(space, user)
        empty_list(self.api("GET", prefix + "/invites").json(), "invites")
        home = self.url("dav/calendars/" + seg(user) + "/")
        props = list(responses(self.xml("PROPFIND", home, SOURCE_PROPS, 0).content))
        if len(props) != 1 or self.resource(home, props[0][0], child=False).rstrip("/") != home.rstrip("/"):
            raise SyncError("dav-opentodo-dav-home")
        return user

    def ensure(self, source, mapped_key, read_only=False, old_source_name=None):
        user = self.context()
        key = marker(source)
        if mapped_key is not None and mapped_key != key:
            raise SyncError("dav-opentodo-mapped-identity")
        path = "projects/" + seg(key)
        url = self.url("dav/calendars/" + seg(user) + "/" + seg(key) + "/")
        r = self.api("GET", path, accept=(200, 404))
        if r.status_code == 404:
            if mapped_key is not None:
                raise SyncError("dav-opentodo-mapped-project-missing")
            if read_only:
                return None
            root = ET.Element(C + "mkcalendar")
            prop = ET.SubElement(ET.SubElement(root, D + "set"), D + "prop")
            ET.SubElement(prop, D + "displayname").text = source.name
            ET.SubElement(
                ET.SubElement(prop, C + "supported-calendar-component-set"), C + "comp", name="VTODO"
            )
            self.xml("MKCALENDAR", url, ET.tostring(root, encoding="unicode"), 0, accept=(201,))
            r = self.api("GET", path)
        project = r.json()
        if (
            str(project.get("id", "")) != key
            or type(project.get("workspace_id")) not in (int, str)
            or str(project["workspace_id"]) != self.workspace
            or project.get("parent_id")
            or project.get("archived")
            or project.get("deleted_at")
        ):
            raise SyncError("dav-opentodo-project-unexpected")
        private_members(self.api("GET", path + "/members").json(), user)
        empty_list(self.api("GET", path + "/public-links").json(), "links")
        empty_list(self.api("GET", path + "/invites").json(), "invites")
        current = project["name"]
        if rename_value(current, old_source_name, source.name) and not read_only:
            root = ET.Element(D + "propertyupdate")
            props = ET.SubElement(ET.SubElement(root, D + "set"), D + "prop")
            ET.SubElement(props, D + "displayname").text = source.name
            r = self.xml("PROPPATCH", url, ET.tostring(root, encoding="unicode"), 0)
            if not any(D + "displayname" in props for _, props in responses(r.content)):
                raise SyncError("dav-opentodo-project-rename")
            current = source.name
        # Confirm that this DAV credential also sees this exact project in tasks mode.
        stats = list(responses(self.xml("PROPFIND", url, SOURCE_PROPS, 0).content))
        if len(stats) != 1 or self.resource(url, stats[0][0], child=False).rstrip("/") != url.rstrip("/"):
            raise SyncError("dav-opentodo-project-scope")
        types = stats[0][1].get(C + "supported-calendar-component-set")
        if types is None or {p.get("name") for p in types.findall(C + "comp")} != {"VTODO"}:
            raise SyncError("dav-opentodo-task-scope")
        return self.issue(Collection(key, current, url))


class Vikunja(DAV):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.parent = int(cfg["parent_id"])
        if self.parent <= 0:
            raise SyncError("dav-vikunja-missing-parent")
        self.link_sharing = None

    def private(self, project):
        pid = project["id"]
        if (
            not isinstance(pid, int)
            or pid <= 0
            or (project.get("owner") or {}).get("username") != self.username
            or project.get("is_archived")
        ):
            raise SyncError("dav-vikunja-project-owner")
        groups = ["users", "teams"]
        if self.link_sharing is None:
            info = self.request("GET", self.url("api/v1/info")).json()
            self.link_sharing = info.get("link_sharing_enabled")
            if not isinstance(self.link_sharing, bool):
                raise SyncError("dav-vikunja-link-settings")
        if self.link_sharing:
            groups.append("shares")
        for group in groups:
            result = self.api("GET", f"projects/{pid}/{group}").json()
            if result != []:
                raise SyncError("dav-vikunja-project-shared")

    def find(self, description):
        page = 1
        found = []
        while True:
            r = self.api("GET", "projects", params={"page": page, "per_page": 50})
            rows = r.json()
            if not isinstance(rows, list):
                raise SyncError("dav-vikunja-project-list")
            found.extend(
                p
                for p in rows
                if p.get("parent_project_id") == self.parent and p.get("description") == description
            )
            pages = r.headers.get("x-pagination-total-pages")
            if (pages is not None and page >= int(pages)) or (pages is None and len(rows) < 50):
                break
            page += 1
            if page > 1000:
                raise SyncError("dav-vikunja-pagination")
        if len(found) > 1:
            raise SyncError("dav-vikunja-duplicate-project")
        return found[0] if found else None

    def ensure(self, source, mapped_key, read_only=False, old_source_name=None):
        parent = self.api("GET", f"projects/{self.parent}").json()
        if parent.get("id") != self.parent or parent.get("parent_project_id"):
            raise SyncError("dav-vikunja-private-parent")
        self.private(parent)
        parent_url = self.url(f"dav/projects/{self.parent}/")
        self.xml("PROPFIND", parent_url, SOURCE_PROPS, 0)
        description = marker(source)
        if mapped_key is not None:
            pid = int(mapped_key)
            p = self.api("GET", f"projects/{pid}").json()
        else:
            p = self.find(description)
        if p is None:
            if read_only:
                return None
            p = self.api(
                "PUT",
                "projects",
                json={"title": source.name, "description": description, "parent_project_id": self.parent},
                accept=(200, 201),
            ).json()
        pid = p["id"]
        # A fresh GET includes the owner for a newly created project.
        p = self.api("GET", f"projects/{int(pid)}").json()
        if (
            p.get("id") != pid
            or p.get("parent_project_id") != self.parent
            or p.get("description") != description
        ):
            raise SyncError("dav-vikunja-project-identity")
        self.private(p)
        title = p["title"]
        if rename_value(title, old_source_name, source.name) and not read_only:
            payload = {
                k: p[k]
                for k in (
                    "description",
                    "identifier",
                    "hex_color",
                    "is_favorite",
                    "is_archived",
                    "position",
                    "parent_project_id",
                )
                if k in p
            }
            payload["title"] = source.name
            title = self.api("POST", f"projects/{pid}", json=payload).json()["title"]
            if title != source.name:
                raise SyncError("dav-vikunja-rename")
        return self.issue(Collection(str(pid), title, self.url(f"dav/projects/{pid}/")))

    def confirm_revision(self, coll, previous):
        # Vikunja 2.4 uses second-precision ETags. Let the previous revision's
        # second expire and compare the latest representation before its CAS.
        match = re.fullmatch(r'"[0-9]+-([0-9]+)"', previous.etag)
        if not match:
            raise SyncError("dav-vikunja-etag-syntax")
        remaining = int(match[1]) + 2 - time.time()
        if remaining > 4:
            raise SyncError("dav-vikunja-clock")
        if remaining > 0:
            time.sleep(remaining)
        fresh = self._read(coll, previous.href)
        if fresh.etag != previous.etag or previous.ics.splitlines() != fresh.ics.splitlines():
            raise ConcurrentChange("dav-vikunja-write-race")


def clients(cfg):
    return Nextcloud(cfg["nextcloud"]), {
        "opentodo": OpenTodo(cfg["opentodo"]),
        "vikunja": Vikunja(cfg["vikunja"]),
    }
