"""Ensure book reservations cannot cross the shared Tidarr music bridge."""
import contextlib
import http.client
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

import booksab30 as books
from lidarr29_engine import gate167, indexer

ALBUM = "42"
BODY = b'<meta type="title">Tidarr Album 42|lossless</meta>'
HISTORY = [
    dict(status="Completed", nzo_id="Tidarr_NZO_42", name="Reserved for books", storage="/downloads/42"),
    dict(status="Completed", nzo_id="tidarr_nzo_43", name="Other work", storage="/downloads/43")
]


class Isolation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, BA_BOOK30="1", BA22_ROOT=str(self.root)))
        self.state = self.root / "book30"
        with books._db(self.state) as db:
            db.execute("""INSERT INTO jobs(ref,client,service,job,title,submitted,hidden)
                VALUES('42','listenarr','tidarr','Listenarr_label_42','Reserved for books',1,1)""")
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("No requests")))
        self.proxy = self.enterContext(patch.object(indexer, "forward_sab"))

    def feed(self):
        native = SimpleNamespace(parts=urlsplit("http://fixture:8444"), key="dummy")
        albums = [dict(id=i, title="Example", type="ALBUM", artist=dict(name="Name"),
                       numberOfTracks=2, releaseDate="2026-01-01", audioQuality="LOSSLESS") for i in [42,43]]
        feed = indexer.catalog_feed(albums, native)
        raw = indexer.filter_feed(feed, {"albums": {"items": albums}}, {"album": "Example"}, set(), native)
        return [i.text for i in ElementTree.fromstring(raw).findall("channel/item/guid")]

    def test_suppress_search_and_reject_upload_of_previously_cached_link(self):
        self.assertEqual(self.feed(), ["43-lossless"])
        with self.assertRaises(indexer.Problem) as failure:
            indexer.scoped_sab("POST", "mode=addfile", {}, BODY, None, "addfile")
        self.assertEqual(failure.exception.status, 409)
        self.proxy.assert_not_called()
        indexer.scoped_sab("POST", "mode=addfile", {}, BODY.replace(b"42",b"43"), None, "addfile")
        self.proxy.assert_called_once()

    def test_disabled_gateway_bypasses_ledger_and_keeps_music_protocol(self):
        with patch.dict(os.environ, BA_BOOK30="0"), patch.object(books, "owned_ids") as lookup:
            self.assertEqual(self.feed(), ["42-lossless", "43-lossless"])
            self.proxy.return_value = (200, {}, b"original")
            for mode in ("history", "queue"):
                self.assertEqual(indexer.scoped_sab("GET", "mode="+mode, {}, b"", None, mode)[2], b"original")
            indexer.scoped_sab("POST", "mode=addfile", {}, BODY, None, "addfile")
            lookup.assert_not_called()

    def test_each_page_is_scoped_once_and_only_music_reaches_audio_gate(self):
        for mode in ("queue", "history"):
            payload = json.dumps({mode: dict(slots=HISTORY, noofslots=2)}).encode()
            self.proxy.return_value = 200, {}, payload
            with patch.object(books,"owned_ids", wraps=books.owned_ids) as lookup:
                code, headers, raw = indexer.scoped_sab("GET", "mode="+mode, {}, b"", None, mode)
                self.assertEqual(code, 200)
                page = json.loads(raw)[mode]
                self.assertEqual(page, {"slots": HISTORY[1:], "noofslots":1})
                lookup.assert_called_once_with(self.state)
                self.gate(mode, raw, headers)
                lookup.assert_called_once()
            # Mixed-version startup without a scope header: still filter before inventory.
            self.gate(mode, payload, {})

    def gate(self, mode, raw, headers):
        answer = SimpleNamespace(status=200, length=0, read=lambda _:raw, getheader=headers.get)
        client = Mock()
        client.getresponse.return_value = answer
        gate = Mock()
        gate.filter.side_effect = lambda _, history: history
        request = SimpleNamespace(
            client_address=("127.0.0.1",1), headers=http.client.HTTPMessage(), command="GET",
            path=gate167.PATHS[8081] + "?mode="+mode+"&output=json", respond=Mock(),
            server=SimpleNamespace(gate=gate, source=8081, shadow=True, server_port=8982,
                                   backend=urlsplit("http://127.0.0.1:8980")))
        with patch.object(http.client, "HTTPConnection", return_value=client):
            gate167.Handler.handle_api(request)
        status, data = request.respond.call_args.args[:2]
        self.assertEqual(status, 200)
        page = json.loads(data)[mode]
        self.assertEqual([x["nzo_id"] for x in page["slots"]], ["tidarr_nzo_43"])
        if mode == "history":
            gate.filter.assert_called_once_with(8081, {"slots": HISTORY[1:],"noofslots":1})

    def test_active_music_ownership_and_race(self):
        path = self.root / "lidarr29"
        path.mkdir()
        with contextlib.closing(sqlite3.connect(path / "grabs.sqlite3")) as db, db:
            db.execute("CREATE TABLE sab_submissions (album TEXT PRIMARY KEY, expires INTEGER)")
            db.execute("INSERT INTO sab_submissions VALUES('44',?)",(int(time.time())+600,))
        profile = dict(client="listenarr",live=True,category="listenarr-tidarr")
        body, mime = books._pack(books.nzb("c"*64,"Title"))
        def resolve(token):
            return "44","lossless","Title","Series","Episode",2
        upstream = Mock()
        with self.assertRaises(books.Fault) as deferred:
            books.handle({"mode":"addfile"},body,mime,profile,self.state,upstream,resolve)
        self.assertEqual(deferred.exception.status, 409)
        upstream.assert_not_called()
        with books.album_mutex(self.state, ALBUM):
            with self.assertRaises(indexer.Problem) as busy:
                indexer.scoped_sab("POST", "mode=addfile", {}, BODY, None, "addfile")
            self.assertEqual(busy.exception.status,409)
        self.proxy.assert_not_called()

    def test_corrupt_or_untrusted_ledger_never_releases_work(self):
        file = self.state / books.DATABASE
        file.rename(self.state / "before")
        file.symlink_to(self.state / "before")
        with self.assertRaises(books.Fault):
            self.feed()
        with self.assertRaises(indexer.Problem):
            indexer.scoped_sab("POST", "mode=addfile", {}, BODY, None, "addfile")
        self.proxy.assert_not_called()
