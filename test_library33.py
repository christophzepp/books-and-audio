"""Real HTTPS/OpenSubsonic loopback. Catalogues are synthetic metadata fixtures.
No vendor, third-party account, external name service, streaming or live media.
"""
import contextlib
import hashlib
import ipaddress
import json
import shutil
import socket
import ssl
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

import music22
import library32
import music_audio
import music_discovery
import music_metadata
import music_transfer25 as delivery
import ownmedia31
import test_care25

HOST = "127.0.0.1"
KEY = "synthetic-library-key"
CATALOG = "synthetic-catalogue-key"


def certificate(root):
    """Ephemeral CA + separate TLS server identity, valid only for this IP."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as fmt
    from cryptography.hazmat.primitives.asymmetric import ec
    ca = ec.generate_private_key(ec.SECP256R1())
    private = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    def name(value):
        return x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, value)])
    base = (x509.CertificateBuilder().issuer_name(name("Test33"))
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=1)))
    authority = (base.subject_name(name("Test33")).public_key(ca.public_key())
                 .serial_number(x509.random_serial_number())
                 .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                 .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca.public_key()), False)
                 .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False,
                                              key_encipherment=False, data_encipherment=False,
                                              key_agreement=False, key_cert_sign=True, crl_sign=True,
                                              encipher_only=False, decipher_only=False), critical=True)
                 .sign(ca, hashes.SHA256()))
    leaf = (base.subject_name(name(HOST)).public_key(private.public_key())
            .serial_number(x509.random_serial_number())
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(private.public_key()), False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(HOST))]), False)
            .sign(ca, hashes.SHA256()))
    (root / "authority.pem").write_bytes(authority.public_bytes(fmt.Encoding.PEM))
    (root / "cert.pem").write_bytes(leaf.public_bytes(fmt.Encoding.PEM))
    (root / "server.key").write_bytes(private.private_bytes(
        fmt.Encoding.PEM, fmt.PrivateFormat.PKCS8, fmt.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(root / "cert.pem", root / "server.key")
    return server


class Library(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, mime="application/json", shorten=0):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[:len(body)-shorten])

    def do_GET(self):
        path = urlsplit(self.path)
        args = parse_qs(path.query)
        method = path.path.removeprefix("/library/rest/").removesuffix(".view")
        f = self.server.library
        f.events.append(method)
        if (args.get("apiKey") != [KEY] or args.get("c") != ["BooksAndAudio"]
                or self.headers.get("Authorization") or CATALOG in self.path
                or path.path != "/library/rest/" + method + ".view"):
            return self.send(403, b"{}")
        uid = args.get("id", [""])[0]
        if method == "download" and uid in f.bytes:
            f.downloads.append(uid)
            if f.error == "redirect":
                self.send_response(302)
                self.send_header("Location", "/untrusted")
                self.end_headers()
                return
            return self.send(200, f.bytes[uid], "audio/flac", 20 if f.error == "cut" else 0)
        data = {"status": "ok", "version": "1.16.1", "openSubsonic": True}
        if method == "search3":
            data["searchResult3"] = ({"album": [f.album]} if args.get("albumCount") == ["10"]
                                      else {"song": list(f.songs.values())})
        elif method == "getAlbum" and uid == f.album["id"]:
            data["album"] = dict(f.album, song=list(f.songs.values()))
        elif method == "getSong" and uid in f.songs:
            data["song"] = dict(f.songs[uid], **f.variation)
        else:
            return self.send(404, b"{}")
        self.send(200, json.dumps({"subsonic-response": data}).encode())


@unittest.skipUnless(shutil.which("ffmpeg"), "synthetic FLAC needs ffmpeg")
class LiveLibrary(unittest.TestCase):
    def setUp(self):
        fx = test_care25.Care25()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        self.ctx, self.db = fx.ctx, fx.db
        self.bytes, self.songs, self.events, self.downloads, self.variation = {}, {}, [], [], {}
        self.error = ""
        self.album = dict(id="edition", artist="The Birds", name="Garden")
        for i in range(1, 3):
            meta = self.db.get(ownmedia31.UPLOAD + fx.fill(i))
            key = "test-" + str(i)
            self.bytes[key] = music_metadata.path_of(meta).read_bytes()
            self.songs[key] = dict(id=key, albumId="edition", album="Garden", title="Bird "+str(i),
                artist="The Birds", track=i, discNumber=1, duration=1, suffix="flac",
                bitDepth=meta["proof"]["bits"], samplingRate=meta["proof"]["rate"],
                size=meta["size"], updated="2026-03-04", url="https://unused.invalid/ignored")
        server = ThreadingHTTPServer((HOST, 0), Library)
        self.addCleanup(server.server_close)
        server.library = self
        server.socket = certificate(fx.root).wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever,args=(.01,),daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.enterContext(patch.object(requests.adapters, "DEFAULT_CA_BUNDLE_PATH", str(fx.root/"authority.pem")))
        self.endpoint = "https://%s:%d/library" % server.server_address
        resolver = socket.getaddrinfo
        def isolated(host, port, *a, **kw):
            if (host, int(port)) != server.server_address:
                raise AssertionError("Only the ephemeral library may be contacted")
            return resolver(host, port, *a, **kw)
        self.enterContext(patch("socket.getaddrinfo", side_effect=isolated))
        self.db.config.update(enabled=True, recommendations=True)
        self.db.put("config", self.db.config)
        self.db.put("transfer-settings", dict(enabled=[*ownmedia31.SOURCES, "subsonic"], count=10, seconds=300, mb=2))
        services = {src:dict(url="https://catalog.invalid", secret="!"+CATALOG, scope="DE")
                    for src in ownmedia31.SOURCES}
        services["subsonic"] = dict(url=self.endpoint,secret="!"+KEY,auth="api")
        self.db.put("discovery", services)
        self.configure("subsonic", active=True)
        for src in ownmedia31.SOURCES:
            self.configure(src, own_active=True)

    def configure(self, src, **kw):
        cfg = delivery.public(self.db, src)
        delivery.config(self.db, self.ctx, src, dict(confirm=True, revision=cfg["revision"], **kw))

    def select(self, src, album=False, i=1):
        title = "Garden" if album else "Bird "+str(i)
        entry = dict(id="fixture-ID", title=title, artist=dict(name="The Birds"), artists=[dict(name="The Birds")],
                     album=dict(title="Garden"), trackCount=2, nb_tracks=2)
        mode = "default"
        if src == "lucida":
            metadata = dict(results=dict(success=True, results={"albums" if album else "tracks":[entry]}))
        elif src == "streamrip":
            mode = "deezer_album" if album else "deezer_track"
            metadata = dict(data=[entry])
        else:
            metadata = dict(items=[dict(id=dict(videoId="fixture-ID"),snippet=dict(
                title="The Birds - "+title,channelTitle="The Birds - Topic"))])
        with patch.object(music_discovery, "request", return_value=metadata):
            result = music_discovery.fetch(self.db,self.ctx,dict(source=src, query="Bird",mode=mode))
        self.params = dict(source=src,batch=result["batch"],ids=[result["rows"][0]["id"]])

    def call(self, operation, **options):
        return music_discovery.execute(self.db,None,"delivery_"+operation,dict(self.params,**options),self.ctx)

    def submit(self):
        options = self.call("library32")
        choices = [item["token"] for item in options["rows"]]
        self.assertTrue(choices)
        preview = self.call("preview",library32=choices)
        response = self.call("confirm",library32=choices,authorized=True,key=preview["key"])
        for sensitive in (KEY, CATALOG, self.endpoint, "unused.invalid"):
            self.assertNotIn(sensitive,json.dumps([options,preview,response]))
        self.key = response["rows"][0]["id"]

    def current(self):
        return self.db.get(delivery.STORE+"job:"+self.key)

    def tick(self):
        self.assertTrue(delivery.tick(self.db,self.ctx))
        return self.current()

    def restart(self):
        self.db.db.close()
        self.db = music22.Store(self.enterContext(contextlib.closing(
            music22.pgmodules31.open_db(self.ctx["root"]/"music.sqlite", isolation_level=None))))

    def assert_ready(self, result, identifiers):
        self.assertEqual(result["status"],"ready", result["note"])
        self.assertEqual(len(result["entries"]), len(identifiers))
        for key, source in zip(result["entries"], identifiers, strict=True):
            entry = self.db.get(ownmedia31.UPLOAD+key)
            self.assertEqual(entry["original31"], hashlib.sha256(self.bytes[source]).hexdigest())
            self.assertEqual(entry["transfer"], self.key)
            self.assertEqual(music_metadata.path_of(entry).read_bytes(), self.bytes[source])

    def test_three_catalogue_parsers_and_one_https_library(self):
        self.select("lucida")
        self.submit()
        self.assertEqual(self.events, ["search3"]*3)
        self.restart()
        self.assert_ready(self.tick(),["test-1"])
        self.select("streamrip", i=2)
        self.submit()
        self.assert_ready(self.tick(),["test-2"])
        self.select("youtube")
        with self.assertRaisesRegex(music_audio.Review, "bereits"):
            self.submit()
        self.assertEqual(self.downloads,["test-1","test-2"])

    def test_youtube_topic_uses_only_independent_original(self):
        self.select("youtube")
        self.submit()
        self.assert_ready(self.tick(),["test-1"])
        self.assertEqual(self.events, ["search3"]*3 + ["getSong","download"])

    def test_album_disk_order_registration(self):
        self.select("streamrip", album=True)
        self.submit()
        self.assert_ready(self.tick(),["test-1","test-2"])

    def test_interrupted_response_retries_after_restart_without_duplicates(self):
        self.select("lucida")
        self.submit()
        self.error = "cut"
        failed = self.tick()
        self.assertEqual(failed["status"],"queued",failed["note"])
        self.assertGreater(failed["not_before"], time.time())
        self.restart()
        self.assertFalse(delivery.tick(self.db,self.ctx))
        self.error = ""
        with patch.object(time,"time",return_value=failed["not_before"]+1):
            self.assert_ready(self.tick(),["test-1"])
        self.assertFalse(delivery.tick(self.db,self.ctx))

    def test_redirect_is_never_followed(self):
        self.select("youtube")
        self.submit()
        self.error = "redirect"
        self.assertEqual(self.tick()["status"],"review")
        self.assertEqual(self.events[-1],"download")
        self.assertNotIn("untrusted", str(self.events))

    def test_interrupted_registration_recovers_atomically_without_network(self):
        self.select("lucida", album=True)
        self.submit()
        write = music_metadata.store
        applied = []
        def partial(db, row):
            if applied:
                raise KeyboardInterrupt
            applied.append(row["id"])
            return write(db, row)
        with patch.object(music_metadata, "store", side_effect=partial):
            with self.assertRaises(KeyboardInterrupt):
                self.tick()
        self.assertEqual(len(applied),1)
        unfinished = self.current()
        self.assertEqual(unfinished["status"], "copying")
        for row in unfinished["register33"]:
            self.assertIsNone(self.db.get(ownmedia31.UPLOAD + row["id"]))
            self.assertIsNone(self.db.get("transfer-own:" + row["original31"]))
        self.restart()
        self.events.clear()
        self.assert_ready(self.tick(), ["test-1","test-2"])
        self.assertEqual(self.events, [])
        self.assertFalse(delivery.tick(self.db, self.ctx))
        repeat = self.call("library32")["rows"]
        self.assertTrue(all(item["reserved"] and item["state"] == "ready" for item in repeat))
        self.assertEqual(repeat[0]["original33"], hashlib.sha256(self.bytes["test-1"]).hexdigest())

    def test_changed_copy_does_not_publish_any_entry_after_restart(self):
        self.select("streamrip", album=True)
        self.submit()
        with patch.object(library32, "publish", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.tick()
        entries = self.current()["register33"]
        music_metadata.path_of(entries[1]).write_bytes(b"changed")
        self.restart()
        self.events.clear()
        failed = self.tick()
        self.assertEqual(failed["status"],"review")
        self.assertEqual(self.events, [])
        for row in entries:
            self.assertIsNone(self.db.get(ownmedia31.UPLOAD + row["id"]))
        with self.assertRaises(music_audio.Review):
            self.call("retry",id=self.key,confirm=True)

    def test_changed_library_and_lost_reservation_prevent_replay(self):
        self.select("lucida")
        self.submit()
        self.restart()
        self.configure("subsonic", active=True, priority=45)
        self.events.clear()
        self.assertEqual(self.tick()["status"],"review")
        with self.assertRaises(music_audio.Review):
            self.call("retry",id=self.key,confirm=True)
        self.configure("subsonic", active=True)
        self.db.put(self.current()["reservations33"][0],"another")
        with self.assertRaises(music_audio.Review):
            self.call("retry",id=self.key,confirm=True)
        self.assertFalse(self.events)

    def test_same_bytes_via_new_server_id_and_other_catalogue_cannot_be_registered_twice(self):
        self.select("lucida")
        self.submit()
        self.assert_ready(self.tick(),["test-1"])
        self.songs["alias"] = dict(self.songs.pop("test-1"), id="alias")
        self.bytes["alias"] = self.bytes["test-1"]
        self.select("youtube")
        self.submit()
        self.restart()
        failed = self.tick()
        self.assertEqual(failed["status"], "review")
        self.assertFalse(failed["entries"])
        self.assertIn("bereits",failed["note"])

    def test_denied_credential_stops_before_media_and_without_retries(self):
        self.select("streamrip")
        self.submit()
        self.ctx["unseal"] = lambda _: "invalid-credential"
        result = self.tick()
        self.assertEqual(result["status"],"review")
        self.assertFalse(result["tries"])
        self.assertFalse(self.downloads)

    def test_decoder_duration_must_match_approved_record(self):
        self.songs["test-1"]["duration"] = 92
        self.select("youtube")
        self.submit()
        failed = self.tick()
        self.assertEqual(failed["status"],"review")
        self.assertFalse(failed["entries"])
