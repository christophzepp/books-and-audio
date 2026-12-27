"""Loopback-only integration checks for the installed Newznab and SAB handlers."""
import contextlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from lidarr29_engine import indexer
from lidarr29_engine.sab_history import SAB_PATH


LIDARR = "lidarr-local-fixture"
TIDARR = "tidarr-local-fixture"
QUERY = "/api?t=music&artist=Example&album=Demo"
DESCRIPTOR = b'<meta type="title">Tidarr Album 42|hires_lossless</meta>'


class LocalUpstream(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def request_fixture(self):
        srv = self.server
        u = urlsplit(self.path)
        p = {k: v[0] for k, v in parse_qs(u.query).items()}
        data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        srv.calls.append((self.command, u.path, p, data))
        if self.headers.get("X-Api-Key", p.get("apikey")) != srv.key:
            return 401, "Bad credentials"
        if srv.fail:
            return 500, srv.key
        if srv.key == LIDARR:
            if u.path == "/api/v1/artist":
                return 200, [dict(id=10, artistName="Example", monitored=True)]
            if u.path == "/api/v1/album":
                return 200, [dict(id=11, artistId=10, albumType="Album", title="Demo", monitored=True,
                                  anyReleaseOk=False, releases=[dict(albumId=11, id=12, monitored=True, trackCount=1)])]
            if u.path == "/api/v1/track":
                return 200, srv.tracks
            if u.path in ("/api/v1/queue", "/api/v1/blocklist", "/api/v1/history"):
                rows = srv.rows.get(u.path, [])
                return 200, dict(records=rows, totalRecords=len(rows))
        else:
            if u.path == "/api/lidarr" and p.get("t") == "caps":
                return 200, "<caps><searching><music-search/></searching></caps>"
            if u.path == "/api/lidarr":
                return 200, "<rss><channel><item><title>test</title></item></channel></rss>"
            if u.path == "/proxy/tidal/v2/search":
                return 200, {"albums": {"items": srv.albums}}
            if u.path == "/proxy/tidal/v1/albums/42/tracks":
                return 200, dict(offset=0, totalNumberOfItems=1, items=[
                    dict(album=dict(id=42), title="Demo", id=33, artist=dict(name="Example"),
                         duration=42, trackNumber=1, volumeNumber=1, audioQuality="LOSSLESS")])
            if u.path == "/api/queue/list":
                return 200, dict(queue=srv.queue, offset=0, total=len(srv.queue))
            if u.path == SAB_PATH and self.command == "POST":
                srv.queue.append(dict(id=42, source="lidarr", type="album", quality="max", status="processing"))
                return 200, dict(status=True, nzo_ids=["tidarr_nzo_42"])
            if u.path == SAB_PATH:
                return 200, {p["mode"]: {"slots": []}}
        return 404, "Unexpected route"

    def do_GET(self):
        status, value = self.request_fixture()
        data = (value if isinstance(value, str) else json.dumps(value)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET


class Indexer(unittest.TestCase):
    def start(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:" + str(server.server_port)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = dict(cooldown_hours=24, country="DE", lidarr_key=LIDARR, tidarr_key=TIDARR)
        for name in ("lidarr", "tidarr"):
            server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), LocalUpstream))
            server.key, server.calls, server.rows, server.queue, server.fail = (
                self.config[name + "_key"], [], {}, [], False)
            self.config[name + "_url"] = self.start(server)
            setattr(self, name, server)
        info = dict(id=42, artist=dict(name="Example"), title="Demo", type="ALBUM",
                    numberOfTracks=1, releaseDate="2024-01-01", audioQuality="HIRES_LOSSLESS")
        self.tidarr.albums = [info, dict(info, id=43, numberOfTracks=4),
                              dict(info, id=44, audioModes=["DOLBY_ATMOS"]), dict(info, id=45, allowStreaming=False)]
        self.lidarr.tracks = [dict(id=2, albumId=11, artistId=10, foreignTrackId="a", foreignRecordingId="b",
                                    mediumNumber=1, trackNumber=1, duration=42000, title="Demo", trackFileId=3)]

    def launch(self, shadow=True):
        bind = "0.0.0.0" if shadow else "127.0.0.1"
        servers = self.enterContext(indexer.listeners(self.config, bind, 0, self.root, shadow))
        self.assertEqual([s.server_address[0] for s in servers], ["127.0.0.1"])
        self.indexer = servers[0]
        self.start(self.indexer)

    def request(self, path, method="GET", body=None, key=TIDARR, expected=200):
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.indexer.server_port, timeout=5)) as c:
            c.request(method, path, body=body, headers={"X-Api-Key": key} if key else {})
            response = c.getresponse()
            data = response.read()
            self.assertEqual(response.status, expected, data)
            return data

    def test_shadow_scope_editions_and_caching(self):
        self.launch()
        caps = ET.fromstring(self.request("/api/lidarr/api?t=caps"))
        self.assertEqual(caps.find("searching/music-search").get("searchEngine"), "raw")
        data = self.request(QUERY)
        self.assertNotIn(TIDARR.encode(), data)
        self.assertNotIn(b"/download/", data)
        items = ET.fromstring(data).findall("channel/item")
        self.assertEqual([x.findtext("guid") for x in items], ["42-hires_lossless"])
        self.assertNotIn("24bit", items[0].findtext("title"))
        self.assertEqual(self.tidarr.calls[1][2]["countryCode"], "DE")
        self.tidarr.queue = [dict(id=42, status="processing")]
        self.assertEqual(ET.fromstring(self.request(QUERY)).findall("channel/item"), [])
        self.assertEqual(sum(r[1] == "/proxy/tidal/v2/search" for r in self.tidarr.calls), 1)
        self.assertTrue(all(c[0] == "GET" for c in self.tidarr.calls + self.lidarr.calls))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_shadow_read_only_and_authentication(self):
        self.launch()
        self.request(QUERY, key=None, expected=401)
        self.request(QUERY, key=LIDARR, expected=401)
        self.request("/api?t=search&t=caps", expected=400)
        self.request("/api/lidarr/download/42/hires_lossless", expected=404)
        self.request("/api?t=addurl", expected=400)
        self.request(SAB_PATH + "?mode=addfile", "POST", DESCRIPTOR, expected=403)
        for query in ("mode=addurl", "mode=retry", "mode=queue&name=delete", "mode=history&name=",
                      "mode=history&start=-1", "mode=queue&output=xml", "mode=queue&unknown=1",
                      "mode=queue&limit=1%26name%3Ddelete"):
            self.request(SAB_PATH + "?" + query, expected=403)
        self.assertEqual(self.tidarr.calls + self.lidarr.calls, [])
        for mode in ("version", "history", "queue"):
            self.request(SAB_PATH + "?mode=" + mode + "&output=json&limit=15")
        self.assertEqual(self.tidarr.calls[1][2]["limit"], "500")
        self.assertEqual(self.tidarr.calls[2][2]["limit"], "15")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_grabs_and_submissions_are_respected_without_shadow_writes(self):
        path = self.root / "grabs.sqlite3"
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE grabs(album TEXT PRIMARY KEY, grabbed REAL NOT NULL)")
            db.execute("INSERT INTO grabs VALUES ('expired',0)")
            db.execute("CREATE TABLE sab_submissions(album TEXT PRIMARY KEY, expires INTEGER NOT NULL)")
            db.execute("INSERT INTO sab_submissions VALUES ('42',?)", (int(time.time()) + 600,))
        before = path.read_bytes()
        self.launch()
        self.assertEqual(ET.fromstring(self.request(QUERY)).findall("channel/item"), [])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_reviewed_evidence_requires_the_same_tracks(self):
        studio = self.root / "external"
        self.config["studio_dir"] = studio
        studio.mkdir()
        (studio / "reviewed174.json").write_text(json.dumps({
            "42:hires_lossless:10:11:12": indexer.occupancy(self.lidarr.tracks, 11, 10)}))
        self.launch()
        self.assertEqual(ET.fromstring(self.request(QUERY)).findall("channel/item"), [])
        self.lidarr.tracks[0]["trackFileId"] = 4
        self.assertEqual(len(ET.fromstring(self.request(QUERY)).findall("channel/item")), 1)

    def test_live_studio_manifest_and_download_contract(self):
        studio = self.root / "studio"
        studio.mkdir()
        path = studio / "studio-offers-v1.sqlite3"
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE studio_hints(signature TEXT PRIMARY KEY,kind TEXT,expires REAL)")
            db.execute("CREATE TABLE studio_catalog(aid TEXT,signature TEXT,kind TEXT,manifest TEXT,expires REAL)")
            db.execute("INSERT INTO studio_hints VALUES(?,?,?)",
                       (indexer._hint_key("Example", "Demo", 1), "album", time.time() + 300))
        self.launch(False)
        result = self.request(QUERY + "&apikey=" + TIDARR, key=None)
        url = ET.fromstring(result).find("channel/item/enclosure").get("url")
        self.assertEqual(url, self.config["tidarr_url"] + "/api/lidarr/download/42/hires_lossless?apikey=" + TIDARR)
        with contextlib.closing(sqlite3.connect(path)) as db:
            row = db.execute("SELECT aid,kind,manifest FROM studio_catalog").fetchone()
            self.assertEqual(row[:2], ("42", "album"))
            self.assertEqual(json.loads(row[2])[0][1:5], [42000, 1, 1, "lossless"])
        self.assertFalse(any("/download/" in c[1] for c in self.tidarr.calls))

    def test_live_sab_reservation_and_native_ack(self):
        self.launch(False)
        path = SAB_PATH + "?mode=addfile"
        self.request(SAB_PATH + "?mode=queue&name=delete", expected=403)
        self.request(path, "POST", DESCRIPTOR + DESCRIPTOR, expected=400)
        ack = json.loads(self.request(path, "POST", DESCRIPTOR))
        self.assertEqual(ack["nzo_ids"], ["tidarr_nzo_42"])
        self.tidarr.queue.clear()
        self.request(path, "POST", DESCRIPTOR, expected=409)
        self.assertEqual([r[3] for r in self.tidarr.calls if r[0] == "POST"], [DESCRIPTOR])
        with contextlib.closing(sqlite3.connect(self.root / "grabs.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT album FROM sab_submissions").fetchall(), [("42",)])

    def test_failures_hide_upstream_details(self):
        self.launch()
        self.tidarr.fail = True
        self.assertNotIn(TIDARR.encode(), self.request("/api?t=caps", expected=503))
        self.assertNotIn(TIDARR.encode(), self.request(SAB_PATH + "?mode=history", expected=500))

    def test_live_listener_rejects_wildcards(self):
        with self.assertRaises(ValueError):
            with indexer.listeners(self.config, "0.0.0.0", 0, self.root, False):
                self.fail("Unexpected wildcard bind")


if __name__ == "__main__":
    unittest.main()
