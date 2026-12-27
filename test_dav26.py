"""Native vdirsyncer with disposable DAV HTTP fixtures, never real services."""

import asyncio
import contextlib
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from cryptography.fernet import Fernet

import dav26
from dav26_engine import Refused, child, validate_url
from operations22 import Operations

try:
    from dav26_engine import transport
except ImportError:
    transport = None


def card(uid, name):
    return f"BEGIN:VCARD\nVERSION:3.0\nUID:{uid}\nFN:{name}\nEND:VCARD\n"


def event(uid, name):
    return f"BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:{uid}\nDTSTART:20260701T180000Z\nSUMMARY:{name}\nEND:VEVENT\nEND:VCALENDAR\n"


class Response:
    def __init__(self, status, body="", headers=None):
        self.status = status
        self.content = self
        self.headers = headers or {}
        self.body = body.encode()

    async def iter_chunked(self, _):
        yield self.body


class DAV:
    connector = object()

    def __init__(self):
        self.rows = {"left": {}, "right": {}}
        self.writes = []
        self.credentials = []
        self.redirect = False
        self.bad_etag = False
        self.before_put = None

    def add(self, side, uid, name, kind="contacts"):
        raw = card(uid, name) if kind == "contacts" else event(uid, name)
        href = "/book/" + uid + (".vcf" if kind == "contacts" else ".ics")
        old = self.rows[side].get(href, (0, None))[0]
        self.rows[side][href] = (old + 1, raw)

    @contextlib.asynccontextmanager
    async def request(self, method, url, headers, **kwargs):
        self.credentials.append(urlsplit(url).hostname)
        yield self.reply(method, url, headers, **kwargs)

    def reply(self, method, url, headers, data, allow_redirects):
        assert allow_redirects is False
        path = urlsplit(url).path
        if self.redirect:
            return Response(302, headers={"Location": "https://right.example.invalid/not-authorized/"})
        side = urlsplit(url).hostname.split(".")[0]
        rows = self.rows[side]
        if method == "PUT":
            self.writes.append((side, path, headers))
            assert path.startswith("/book/")
            if self.before_put:
                self.before_put()
            previous = rows.get(path, (0, None))[0]
            if previous and headers.get("If-Match") != '"' + str(previous) + '"':
                return Response(412)
            if not previous and headers.get("If-None-Match") != "*":
                return Response(412)
            rows[path] = (previous + 1, data.decode())
            return Response(201, headers={"ETag": '"' + str(previous + 1) + '"'})
        if method in ("MKCALENDAR", "MKCOL"):
            assert headers["If-None-Match"] == "*"
            self.writes.append((side, path, headers))
            return Response(201)
        assert method in ("PROPFIND", "REPORT")
        payload = ElementTree.fromstring(data)

        def row(href, props):
            return f"<response><href>{href}</href><propstat><prop>{props}</prop><status>HTTP/1.1 200 OK</status></propstat></response>"

        if b"current-user-principal" in data:
            body = row(path, "<current-user-principal><href>/principals/1/</href></current-user-principal>")
        elif b"addressbook-home-set" in data:
            body = row(path, "<ab:addressbook-home-set><href>/</href></ab:addressbook-home-set>")
        elif path in ("/contacts/", "/calendar/"):
            component = "<ab:addressbook/>" if path == "/contacts/" else "<cal:calendar/>"
            body = row("/book/", "<resourcetype><collection/>" + component + "</resourcetype>")
        elif b"displayname" in data:
            body = row(path, "<displayname>My list</displayname>")
        else:
            body = ""
            wanted = [node.text for node in payload.iter("{DAV:}href")] if method == "REPORT" else list(rows)
            for href in wanted:
                n, raw = rows[href]
                typ = "cal:calendar-data" if href.endswith(".ics") else "ab:address-data"
                mime = "text/calendar" if href.endswith(".ics") else "text/vcard"
                tag = "" if self.bad_etag else f'<getetag>"{n}"</getetag>'
                body += row(href, f"<getcontenttype>{mime}</getcontenttype>{tag}<{typ}>{escape(raw)}</{typ}>")
        return Response(
            207,
            '<multistatus xmlns="DAV:" xmlns:ab="urn:ietf:params:xml:ns:carddav" xmlns:cal="urn:ietf:params:xml:ns:caldav">'
            + body
            + "</multistatus>",
        )

    @contextlib.asynccontextmanager
    async def session(self):
        yield self


@unittest.skipUnless(transport, "vdirsyncer 0.21.0 required")
class DAVCases(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(
            patch.dict(os.environ, BA_DAV26="1", BA_DAV26_HOSTS="left.example.invalid,right.example.invalid")
        )
        stack.enter_context(patch.object(socket, "getaddrinfo", side_effect=AssertionError("network")))
        self.db = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.now = 1890000000
        self.ops = Operations(self.db, Fernet.generate_key(), clock=lambda: self.now)
        self.dav = DAV()
        stack.enter_context(patch.object(transport, "session", self.dav.session))
        self.ids = []
        for side in self.dav.rows:
            account = self.call(
                "account",
                name=side,
                kind="caldav",
                username="test",
                password="test-secret",
                cal_url=f"https://{side}.example.invalid/calendar/",
                card_url=f"https://{side}.example.invalid/contacts/",
            )
            self.ids.append(account["accounts"][-1]["id"])
        self.assertFalse(self.dav.credentials)

    def call(self, op="status", **p):
        return dav26.handle(op, p, self.ops)

    def run_job(self):
        claim = dav26._claim(self.ops)
        self.assertTrue(claim)
        asyncio.run(dav26._process(self.ops, claim))
        return self.call()["last"]

    def setup_pair(self, direction="a_to_b", service="contacts", conflict="ask"):
        for key in self.ids:
            self.call("discover", id=key, service=service)
            self.assertTrue(self.run_job()["ok"])
        left, right = self.call()["accounts"]
        d = self.call(
            "pair",
            name="A B",
            service=service,
            direction=direction,
            conflict=conflict,
            a=left["id"],
            b=right["id"],
            ca=next(iter(left["found"][service])),
            cb=next(iter(right["found"][service])),
        )
        self.pair = d["pairs"][0]["id"]
        self.assertEqual(d["pairs"][0]["schedule"], "off")

    def preview(self):
        self.call("preview", id=self.pair)
        return self.run_job()

    def apply(self, preview):
        self.call("apply", id=self.pair, token=preview["token"], confirm=True)
        return self.run_job()

    def test_controlled_upload_and_edit_then_no_resurrection(self):
        self.setup_pair()
        self.dav.add("left", "one", "Alice")
        result = self.preview()
        self.assertEqual(result["planned"], 1)
        self.assertFalse(self.dav.writes)
        self.assertEqual(self.apply(result)["applied"], 1)
        self.assertEqual(self.dav.writes[-1][2]["If-None-Match"], "*")
        self.dav.add("left", "one", "Alice B")
        result = self.preview()
        self.assertEqual(result["counts"], {"update_b": 1})
        self.assertEqual(self.apply(result)["applied"], 1)
        self.assertEqual(self.dav.writes[-1][2]["If-Match"], '"1"')
        self.dav.rows["right"].clear()
        result = self.preview()
        self.assertEqual(result["counts"], {"missing": 1})
        self.assertEqual(self.apply(result)["applied"], 0)
        self.assertEqual(len(self.dav.writes), 2)

    def test_calendar_reverse_and_changed_stale_proof(self):
        self.setup_pair(direction="b_to_a", service="calendar")
        self.dav.add("right", "two", "Termin", "calendar")
        preview = self.preview()
        self.assertEqual(preview["counts"], {"create_a": 1})
        self.dav.add("right", "two", "Termin neu", "calendar")
        self.assertFalse(self.apply(preview)["ok"])
        self.assertFalse(self.dav.writes)
        self.assertEqual(self.apply(self.preview())["applied"], 1)
        self.assertEqual(self.dav.writes[-1][0], "left")

    def test_conflict_and_automation(self):
        self.setup_pair(direction="both")
        self.dav.add("left", "one", "A")
        self.dav.add("right", "one", "B")
        self.assertEqual(self.preview()["counts"], {"conflict": 1})
        with self.assertRaises(ValueError):
            self.call("schedule", id=self.pair, schedule="sync", interval=300, confirm=True)
        self.apply(self.preview())
        self.call("schedule", id=self.pair, schedule="sync", interval=300, confirm=True)
        self.assertIsNone(dav26._claim(self.ops))
        self.dav.add("left", "three", "B")
        self.now += 301
        self.assertEqual(self.run_job()["applied"], 1)
        self.assertEqual(len(self.dav.writes), 1)

    def test_account_secrets_hidden_no_replay_after_restart(self):
        self.assertNotIn("test-secret", json.dumps(self.call()))
        self.call("discover", id=self.ids[0], service="contacts")
        dav26._recover(self.ops)
        self.assertIsNone(dav26._claim(self.ops))
        self.assertFalse(self.dav.credentials)
        for file in self.db.iterdir():
            if file.is_file():
                self.assertNotIn(b"test-secret", file.read_bytes())

    def test_invalid_urls_and_http_redirect_cannot_forward_credentials(self):
        for url in (
            "http://left.example.invalid/",
            "https://left.example.invalid:9999/",
            "https://victim.invalid/",
            "https://left.example.invalid/%2e%2e/secrets",
            "https://left.example.invalid/?api=key",
            "https://secret@left.example.invalid/",
        ):
            with self.assertRaises(Refused):
                validate_url(url, "caldav")
        with self.assertRaises(Refused):
            child("https://left.example.invalid/book/", "/other/f.ics", "caldav")
        self.dav.redirect = True
        self.call("discover", id=self.ids[0], service="contacts")
        self.assertFalse(self.run_job()["ok"])
        self.assertEqual(self.dav.credentials, ["left.example.invalid"])

    def test_create_requires_positive_confirmation_and_collection_guard(self):
        for name in ("..", "/test", "Invalid#fragment"):
            with self.assertRaises(ValueError):
                self.call("create", id=self.ids[0], name=name, service="contacts", confirm=True)
        with self.assertRaises(ValueError):
            self.call("create", id=self.ids[0], name="test", service="contacts", confirm=1)
        self.call("create", id=self.ids[0], name="test", service="contacts", confirm=True)
        self.assertTrue(self.run_job()["ok"])
        self.assertEqual(self.dav.writes[0][1], "/test")

    def test_count_only_never_downloads_bodies(self):
        self.setup_pair()
        self.dav.add("left", "one", "Probe")
        with patch.object(transport.dav.CardDAVStorage, "get_multi", side_effect=AssertionError):
            self.call("count", id=self.pair)
            result = self.run_job()
            self.assertTrue(result["count_only"])
            self.assertEqual(result["counts"], {"drift": 1})
            self.call("schedule", id=self.pair, schedule="check", interval=3600, confirm=True)
            self.now += 3600
            self.assertTrue(self.run_job()["count_only"])
            self.assertFalse(self.dav.writes)

    def test_disabled_gate_expired_approval_and_removal(self):
        with patch.dict(os.environ, BA_DAV26="0"):
            self.assertFalse(self.call()["available"])
            with self.assertRaises(ValueError):
                self.call("discover", id=self.ids[0], service="contacts")
        self.setup_pair()
        self.dav.add("left", "one", "First")
        token = self.preview()["token"]
        self.now += 300
        with self.assertRaises(ValueError):
            self.call("apply", id=self.pair, confirm=True, token=token)
        with self.assertRaises(ValueError):
            self.call("remove", type="accounts", id=self.ids[0], confirm=True)
        self.call("remove", type="pairs", id=self.pair, confirm=True)
        self.call("remove", type="accounts", id=self.ids[0], confirm=True)
        self.assertEqual(len(self.call()["accounts"]), 1)
        self.assertFalse(self.dav.writes)

    def test_concurrent_target_change_is_not_overwritten(self):
        self.setup_pair()
        self.dav.add("left", "one", "Same")
        self.dav.add("right", "one", "Same")
        self.assertTrue(self.apply(self.preview())["ok"])
        self.dav.add("left", "one", "Source edit")
        self.dav.before_put = lambda: self.dav.add("right", "one", "Independent edit")
        self.assertFalse(self.apply(self.preview())["ok"])
        self.assertIn("Independent edit", self.dav.rows["right"]["/book/one.vcf"][1])
        self.assertFalse(self.call()["pairs"][0]["reviewed"])

    def test_duplicate_uid_missing_etags_and_invitation(self):
        self.setup_pair(service="calendar")
        self.dav.add("left", "one", "Original", "calendar")
        raw = event("one", "Duplicate")
        self.dav.rows["left"]["/book/other.ics"] = (1, raw)
        self.assertFalse(self.preview()["ok"])
        self.dav.rows["left"].pop("/book/other.ics")
        self.dav.bad_etag = True
        self.assertFalse(self.preview()["ok"])
        self.dav.bad_etag = False
        self.dav.rows["left"]["/book/one.ics"] = (
            2,
            raw.replace("END:VEVENT", "ATTENDEE:mailto:example@example.invalid\nEND:VEVENT"),
        )
        result = self.preview()
        self.assertEqual(result["counts"], {"invitation": 1})
        self.assertEqual(self.apply(result)["applied"], 0)
        self.assertFalse(self.dav.writes)

    def test_google_code_exchange_single_use_and_secret_masking(self):
        from unittest.mock import AsyncMock

        status = self.call(
            "account", name="Google", kind="google", client_id="clientid", client_secret="clientsecret"
        )
        ident = next(a["id"] for a in status["accounts"] if a["name"] == "Google")
        self.assertNotIn("clientsecret", json.dumps(status))
        oauth = self.call("oauth", id=ident)
        query = parse_qs(urlsplit(oauth["authorize"]).query)
        self.assertIn("code_challenge", query)
        self.assertNotIn("clientsecret", oauth["authorize"])
        with self.assertRaises(ValueError):
            self.call("exchange", id=ident, redirect=dav26.OAUTH_REDIRECT + "?code=ok&state=wrong")
        redirect = dav26.OAUTH_REDIRECT + "?code=ok&state=" + query["state"][0]
        self.call("exchange", id=ident, redirect=redirect)
        with patch.object(
            transport, "google_token", AsyncMock(return_value={"refresh_token": "fake-refresh"})
        ):
            self.assertTrue(self.run_job()["ok"])
        self.assertNotIn("fake-refresh", json.dumps(self.call()))
        with self.assertRaises(ValueError):
            self.call("exchange", id=ident, redirect=redirect)

    def test_queued_cancel_and_recover_pending_writes(self):
        self.setup_pair()
        self.dav.add("left", "one", "test")
        preview = self.preview()
        job = self.call("apply", id=self.pair, token=preview["token"], confirm=True)["job"]
        self.call("cancel", id=job["id"])
        self.assertIsNone(dav26._claim(self.ops))
        with self.assertRaises(ValueError):
            self.call("apply", id=self.pair, token=preview["token"], confirm=True)
        preview = self.preview()
        self.call("apply", id=self.pair, token=preview["token"], confirm=True)
        dav26._claim(self.ops)
        dav26._recover(self.ops)
        self.assertIsNone(dav26._claim(self.ops))
        self.assertFalse(self.dav.writes)

    def test_append_only_schedule_does_not_replace_edited_contact(self):
        self.setup_pair()
        self.dav.add("left", "one", "A")
        self.apply(self.preview())
        self.call("schedule", id=self.pair, schedule="append", interval=600, confirm=True)
        self.dav.add("left", "one", "B")
        self.now += 600
        self.assertEqual(self.run_job()["counts"], {"manual": 1})
        self.assertEqual(len(self.dav.writes), 1)

    def test_manual_conflict_choice_not_applied_autonomously(self):
        self.setup_pair(direction="both", conflict="a wins")
        self.dav.add("left", "one", "A")
        self.dav.add("right", "one", "B")
        self.assertEqual(self.apply(self.preview())["applied"], 1)
        self.call("schedule", id=self.pair, schedule="sync", interval=300, confirm=True)
        self.dav.add("left", "one", "C")
        self.dav.add("right", "one", "D")
        self.now += 301
        self.assertEqual(self.run_job()["counts"], {"conflict": 1})
        self.assertEqual(len(self.dav.writes), 1)
