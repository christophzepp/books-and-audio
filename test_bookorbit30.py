"""Offline cross-checks for BookOrbit v3.13.0's native Newznab + SABnzbd contract.

Reference adapters in bookorbit/bookorbit@c79c0a5 under server/src/modules/book-request:
indexers/adapters/newznab.adapter.ts and download-clients/adapters/sabnzbd.adapter.ts.
No real search, media, remote credentials, or live requests.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

import bookindex30
import booksab30
import booksources30


class BookOrbitContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state"
        self.staging = self.root / "tidarr"
        self.staging.mkdir()
        self.profile = dict(client="bookorbit", enabled=True, live=True, language="de",
                            category="bookorbit-tidarr", sab_category="bookorbit", sab_enabled=False,
                            tidarr_path="/downloads/tidarr", staging=str(self.staging),
                            origin="http://indexer.invalid/bookorbit")
        self.token = "b" * 64
        self.job_name = "bookorbit-7-" + "c"*64 + "-Das Geheimnis"
        self.queue = []
        self.submissions = 0

    def fake_backend(self, service, params, body, content_type):
        if service == "native":
            return dict(queue=self.queue, offset=0, total=len(self.queue))
        if service == "descriptor":
            self.assertEqual(params, {"id": "123", "quality": "lossless"})
            return b'<nzb><head><meta type="title">Tidarr Album 123|lossless</meta></head></nzb>'
        self.assertEqual(service, "tidarr")
        self.assertEqual(params["mode"], "addfile")
        self.assertNotIn(self.job_name.encode(), body)
        self.submissions += 1
        self.queue.append(dict(id=123, source="lidarr", type="album", quality="high",
                               artist="Johanna Kapitel", title="Das Geheimnis (Hörbuch)", status="download"))
        return {"status": True, "nzo_ids": ["tidarr_nzo_123"]}

    def search(self, query):
        self.assertEqual(query, "Das Geheimnis Johanna Kapitel")
        return [dict(id=123, artist={"name": "Johanna Kapitel"}, title="Das Geheimnis (Hörbuch)",
                     numberOfTracks=1, releaseDate="2026-01-15", audioQuality="LOSSLESS",
                     language="de", allowStreaming=True)]

    def indexer(self, **args):
        def link(rel, quality):
            self.release = (rel.album_id, quality, rel.title, rel.artist, rel.album, rel.tracks)
            return self.profile["origin"] + "/nzb/" + self.token + ".nzb"

        result = bookindex30.respond(args, self.profile, self.search, link)
        return ElementTree.fromstring(result)

    def call(self, mode, body=b"", content_type="", **params):
        def resolve(token):
            self.assertEqual(token, self.token)
            return self.release

        return booksab30.handle(dict(params, mode=mode, output="json"), body, content_type,
                                 self.profile, self.state, self.fake_backend, resolve)

    def post(self, **params):
        rss = self.indexer(t="search", cat="3030", q="Das Geheimnis Johanna Kapitel",
                           extended="1", limit="50")
        item = rss.find("channel/item")
        self.assertTrue(item.findtext("title"))
        self.assertTrue(item.findtext("guid"))
        self.assertEqual(item.findtext("link"), self.profile["origin"] + "/nzb/" + self.token + ".nzb")
        nzb = booksab30.nzb(self.token, self.release[2])
        self.assertIn(b"<nzb", nzb[:4096])
        self.assertTrue(ElementTree.fromstring(nzb).tag.endswith("nzb"))
        body = (b'--orbit-boundary\r\nContent-Disposition: form-data; name="name"; filename="book.nzb"\r\n'
                b'Content-Type: application/x-nzb\r\n\r\n' + nzb + b'\r\n--orbit-boundary--\r\n')
        return self.call("addfile", body, "multipart/form-data; boundary=orbit-boundary",
                         cat=self.profile["category"], nzbname=params.get("nzbname", self.job_name))

    def slots(self, mode):
        return self.call(mode, start="0", limit="1001")[mode]["slots"]

    def test_native_client_checks_and_stable_membership(self):
        self.assertEqual(self.indexer(t="caps").tag, "caps")
        self.assertTrue(self.call("version")["version"])
        categories = self.call("get_config", section="categories")["config"]["categories"]
        self.assertEqual([row["name"] for row in categories], ["bookorbit-tidarr"])
        self.assertEqual(self.slots("queue"), [])
        self.assertEqual(self.slots("history"), [])
        [job] = self.post()["nzo_ids"]
        self.assertEqual(self.post()["nzo_ids"], [job])
        self.assertEqual(self.submissions, 1)
        [slot] = self.slots("queue")
        self.assertEqual((slot["filename"], slot["cat"]), (self.job_name, self.profile["category"]))
        self.assertEqual(slot["nzo_id"], job)
        self.queue[0]["status"] = "finished"
        folder = self.staging / "123"
        folder.mkdir()
        (folder / "test.flac").write_bytes(b"placeholder for file counting")
        [item] = self.slots("history")
        self.assertEqual((item["name"], item["category"]), (self.job_name, self.profile["category"]))
        self.assertEqual((item["nzo_id"], item["status"], item["storage"]),
                         (job, "Completed", "/downloads/tidarr/123"))
        self.assertEqual(self.slots("queue"), [])
        with self.assertRaises(booksab30.Fault):
            self.call("history", name="delete", value=job, del_files="1", archive="0")
        self.assertTrue((folder / "test.flac").exists())
        self.assertEqual(self.slots("history"), [item])

    def test_refuses_foreign_and_reassigned_ownership(self):
        with self.assertRaises(booksab30.Fault):
            self.post(nzbname="foreign")
        self.assertEqual(self.submissions, 0)
        self.post()
        with self.assertRaises(booksab30.Fault):
            self.post(nzbname=self.job_name.replace("bookorbit-7-", "bookorbit-8-"))
        self.assertEqual(self.submissions, 1)
        self.profile["client"] = "listenarr"
        self.assertEqual(self.slots("queue"), [])

    def test_scoped_http_contract_with_live_permission(self):
        key = "test-client-key-for-bookorbit"
        profile = dict(booksources30.default("bookorbit"), enabled=True, live=True)
        stored = dict(profiles=dict(bookorbit=profile), secrets=dict(bookorbit=key))
        ops = SimpleNamespace(root=self.root, get=lambda *_: stored)

        def dispatch(path, body=b"", content_type=""):
            return booksources30.dispatch(ops, "POST" if body else "GET", path,
                                          {"Content-Type": content_type}, body, None)

        fake = (self.fake_backend, self.search, "fixed-upstream")
        with patch.object(booksources30, "source", return_value=fake), patch.dict(
                os.environ, BA_BOOK30="1", BA_BOOK30_LIVE="0", BA_BOOK30_HOST="internal",
                BA_BOOK30_STAGING=str(self.staging)):
            path = "/bookorbit/api?t=search&q=Das+Geheimnis+Johanna+Kapitel&limit=50&extended=1&cat=3030"
            with self.assertRaises(booksab30.Fault):
                dispatch(path)
            reply, _ = dispatch(path + "&apikey=" + key)
            self.assertNotIn(key.encode(), reply)
            url = urlsplit(ElementTree.fromstring(reply).findtext("channel/item/link"))
            self.assertEqual((url.hostname, url.query), ("internal", ""))
            descriptor, content_type = dispatch(url.path)
            self.assertEqual(content_type, "application/x-nzb")
            body, content_type = booksab30._pack(descriptor)
            client = "/bookorbit/sab/api?output=json&apikey=" + key
            submit = client + "&mode=addfile&cat=bookorbit-tidarr&nzbname=" + self.job_name.replace(" ", "+")
            with self.assertRaises(booksab30.Fault):
                dispatch(submit, body, content_type)
            self.assertEqual(self.submissions, 0)
            os.environ["BA_BOOK30_LIVE"] = "1"
            receipt, _ = dispatch(submit, body, content_type)
            [job] = json.loads(receipt)["nzo_ids"]
            queue, _ = dispatch(client + "&mode=queue&start=0&limit=1001")
            [slot] = json.loads(queue)["queue"]["slots"]
            self.assertEqual((slot["filename"], slot["nzo_id"]), (self.job_name, job))
