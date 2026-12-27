"""Synthetic client traffic, including exact expected wire arguments and refusal scenarios."""

import tempfile
import unittest
from unittest.mock import patch, Mock
from pathlib import Path
from xmlrpc.client import dumps, loads

import music22
import care24_clients as clients
import care24_rpc as rpc


class Clients(unittest.TestCase):
    @patch("mutagen.File")
    def test_metadata_identifiers_reject_free_links(self, loader):
        import care23_media

        loader.return_value.tags = dict(
            label=["Example"],
            spotify_track_id=["X" * 22],
            spotify_album_id=["https://example.invalid/anything"],
            spotify_artist_id=["spotify:artist:" + "Y" * 22],
        )
        self.assertEqual(
            care23_media.identifiers("input.flac"),
            dict(label="Example", spotify_track="X" * 22, spotify_artist="Y" * 22),
        )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx = dict(
            root=self.root,
            media_allowed=lambda: True,
            seal=lambda s: "sealed" + s,
            unseal=lambda s: s[6:],
            notify=Mock(),
        )
        self.ident = "a" * 40
        self.api = patch("music_clients.Session.fetch")
        self.http = self.api.start()
        self.addCleanup(self.api.stop)
        self.actions = []
        self.params = dict(mode="deny", patterns=["*.exe"], dry=False, enabled=True)

    def call(self, op, **args):
        return music22.handle(
            "cleanup_care_plus_client_" + op, dict(name="Demo", **args), self.ctx
        )

    def setup_profile(self, kind, **opts):
        self.cfg = dict(
            kind=kind,
            category="music",
            url="https://invalid.test",
            secret="sealedKEY",
            user="qa",
            prefix="/files",
        )
        with music22.database(self.ctx) as db:
            db.put("clients", {"Demo": self.cfg})
        info = self.call("load")
        self.assertEqual(self.call("list")["names"], ["Demo"])
        rev = self.call(
            "save",
            revision=info["revision"],
            confirm=True,
            options=info["options"] | self.params | opts,
        )
        self.revision = rev["revision"]

    def offer(self, op):
        sample = self.call("preview", revision=self.revision)
        self.assertEqual(len(sample["rows"]), 1)
        self.assertFalse(self.actions)
        return dict(
            stamp=sample["rows"][0]["actions"][op],
            revision=self.revision,
            cursor=sample["from_cursor"],
            confirm=True,
        )

    def tr(self, route, **p):
        self.assertEqual(route, "/transmission/rpc")
        method = p["json"]["method"]
        args = p["json"]["arguments"]
        if method == "session-get":
            return dict(result="success", arguments={"alt-speed-enabled": self.alt})
        if method == "torrent-get":
            if "ids" in args:
                record = dict(
                    hashString=self.ident,
                    files=[
                        dict(name="x.exe", length=3, bytesCompleted=0),
                        dict(name="A.mp3", length=4, bytesCompleted=0),
                    ],
                    fileStats=[dict(wanted=True), dict(wanted=True)],
                )
            else:
                record = self.transfer
            return dict(result="success", arguments=dict(torrents=[record]))
        self.actions.append((method, args))
        return dict(result="success")

    def transmission(self, **params):
        self.transfer = dict(
            hashString=self.ident,
            name="Disc",
            downloadDir="/files",
            labels=["keep", "music"],
            error=0,
            status=4,
            secondsSeeding=0,
            uploadRatio=0.1,
            percentDone=0.01,
            isPrivate=False,
            trackerStats=[dict(announce="https://tracker.test/a", seederCount=0)],
            downloadedEver=20,
            addedDate=1,
            peersSendingToUs=0,
        )
        self.http.side_effect = self.tr
        self.setup_profile("transmission", **params)

    def test_transmission_only_marks_unwanted_unchanged_files(self):
        self.transmission()
        self.call("apply", **self.offer("skip"))
        self.assertEqual(
            self.actions,
            [("torrent-set", {"ids": [self.ident], "files-unwanted": [0]})],
        )
        self.actions.clear()
        params = self.offer("skip")
        self.transfer["isPrivate"] = True
        with self.assertRaises(ValueError):
            self.call("apply", **params)
        self.assertFalse(self.actions)

    def test_transmission_tracker_evidence_and_keep_labels(self):
        self.transmission(dead=True, dead_strikes=1, ignore_seeders=True)
        stats = self.transfer["trackerStats"][0]
        stats.update(
            seederCount=5,
            lastAnnounceSucceeded=False,
            hasAnnounced=True,
            lastAnnounceResult="unregistered torrent",
            announceState=3,
        )
        self.assertNotIn(
            "tag", self.call("preview", revision=self.revision)["rows"][0]["actions"]
        )
        stats["announceState"] = 1
        self.call("apply", **self.offer("tag"))
        self.assertEqual(
            self.actions,
            [("torrent-set", dict(ids=[self.ident], labels=["keep", "music", "dead"]))],
        )

    def test_alt_limit_suspends_slow_rule(self):
        self.transmission(stale_minutes=1, slow_kib=100)
        self.alt = True
        with patch("care24_clients.time.time", return_value=2000000000) as clock:
            self.call("preview", revision=self.revision)
            for active in (True, False):
                clock.return_value += 70
                self.alt = active
                self.transfer["downloadedEver"] += 100
                status = self.call("preview", revision=self.revision)["rows"][0]
                self.assertEqual("reason" in status, not active)

    def test_unlinked_offer_cancelled_when_hardlink_appears(self):
        self.transmission(unlinked=True)
        self.transfer.update(status=6, percentDone=1)
        (self.root / "Disc").mkdir()
        path = self.root / "Disc" / "sample.flac"
        path.write_bytes(b"code")
        with patch("care23_cross.mounted", return_value=self.root):
            params = self.offer("tag")
            (self.root / "linked").hardlink_to(path)
            with self.assertRaises(ValueError):
                self.call("apply", **params)
            self.assertFalse(self.actions)
            status = self.call("preview", revision=self.revision)["rows"][0]
            self.assertEqual(status["links"], "Hardlinks vorhanden")

    def deluge(self, route, **p):
        method = p["json"]["method"]
        self.assertEqual(route, "/json")
        if method == "auth.login":
            value = True
        elif method == "web.update_ui":
            value = dict(
                torrents={
                    self.ident: dict(
                        name="Album",
                        save_path="/files",
                        label="music",
                        progress=0,
                        state="Downloading",
                        ratio=0,
                        seeding_time=0,
                        private=False,
                    )
                }
            )
        elif method == "core.get_torrent_status":
            value = dict(
                files=[
                    dict(path="Music.flac", index=1, size=2),
                    dict(path="x.exe", index=0, size=5),
                ],
                file_progress=[0, 0],
                file_priorities=self.priorities,
            )
        else:
            self.actions.append((method, p["json"]["params"]))
            value = True
        return dict(error=None, id=p["json"]["id"], result=value)

    def test_deluge_preserves_priority_vector_and_checks_indices(self):
        self.setup_profile("deluge")
        self.priorities = [1, 7]
        self.http.side_effect = self.deluge
        params = self.offer("skip")
        self.priorities = [1, 5]
        with self.assertRaises(ValueError):
            self.call("apply", **params)
        self.call("apply", **self.offer("skip"))
        self.assertEqual(
            self.actions,
            [
                (
                    "core.set_torrent_options",
                    [[self.ident], dict(file_priorities=[0, 5])],
                )
            ],
        )

    def test_utorrent_pex_and_priority_fields(self):
        row = [
            self.ident,
            9,
            "Folder",
            200,
            400,
            80,
            0,
            500,
            0,
            0,
            0,
            "music",
            0,
            0,
            0,
            0,
            0,
            1,
            1,
            "",
            "",
            "name",
            1,
            10,
            0,
            "",
            "/files/Folder",
        ]

        def fetch(route, **p):
            if route.endswith("token.html"):
                return b'<div id="token">TOKEN</div>'
            req = p["params"]
            if "list" in req:
                return dict(torrents=[row])
            if req["action"] == "getprops":
                return dict(props=[dict(hash=self.ident, pex=self.pex)])
            if req["action"] == "getfiles":
                return dict(
                    files=[self.ident, [["x.exe", 4, 0, 2], ["track.mp3", 196, 80, 1]]]
                )
            self.actions.append(req)
            return {"build": 42}

        self.http.side_effect = fetch
        self.setup_profile("utorrent")
        self.pex = -1
        self.assertFalse(self.call("preview", revision=self.revision)["rows"])
        self.pex = 1
        self.call("apply", **self.offer("skip"))
        self.assertEqual(
            self.actions,
            [dict(action="setprio", p=0, f=[0], hash=self.ident, token="TOKEN")],
        )

    def test_rtorrent_applies_flood_tag_only_to_verified_unlinked_folder(self):
        def fetch(route, **p):
            args, method = loads(p["data"])
            if method == "d.multicall2":
                result = [
                    [
                        self.ident,
                        "Folder",
                        0,
                        10,
                        10,
                        0,
                        1500,
                        1,
                        1,
                        90000,
                        "music,keep%20me",
                        "/files/Folder",
                        "/files",
                        1,
                        1,
                    ]
                ]
            else:
                self.actions.append((method, args))
                result = 0
            return dumps((result,), methodresponse=True).encode()

        self.http.side_effect = fetch
        self.setup_profile("rtorrent", unlinked=True, unlinked_target="Ohne Link")
        (self.root / "Folder").mkdir()
        (self.root / "Folder" / "a.flac").write_bytes(b"file")
        with patch("care23_cross.mounted", return_value=self.root):
            self.call("apply", **self.offer("tag"))
        self.assertEqual(
            self.actions,
            [("d.custom1.set", (self.ident.upper(), "music,keep%20me,Ohne%20Link"))],
        )

    def test_rpc_refuses_local_file_deletion(self):
        for kind in ("utorrent", "transmission", "deluge", "rtorrent"):
            self.setup_profile(kind)
            session = rpc.Client(self.cfg, self.ctx)
            self.addCleanup(session.http.close)
            session.entries[self.ident] = {}
            args = dict(hash=self.ident, op="detach", target="", indices=None)
            with (
                patch.object(session, "xml_action") as xml,
                patch.object(session, "utorrent") as ut,
                patch.object(session, "transmission") as tr,
                patch.object(session, "deluge", return_value=[]) as de,
            ):
                clients.mutation(session, args)
                if kind == "utorrent":
                    ut.assert_called_once_with(action="removetorrent", hash=self.ident)
                if kind == "transmission":
                    tr.assert_called_once_with(
                        "torrent-remove",
                        ids=[self.ident],
                        **{"delete-local-data": False},
                    )
                if kind == "deluge":
                    de.assert_called_once_with(
                        "core.remove_torrents", [self.ident], False
                    )
                if kind == "rtorrent":
                    xml.assert_called_once_with("d.erase", self.ident.upper())

    def test_qbit_sync_preserves_existing_patterns(self):
        import json

        self.names = "*.part"

        def qbit(route, **kw):
            if route.endswith("/login"):
                return b"Ok."
            if route.endswith("/info"):
                return []
            if route.endswith("/preferences"):
                return dict(excluded_file_names=self.names)
            self.assertTrue(route.endswith("/setPreferences"))
            posted = json.loads(kw["data"]["json"])
            self.assertEqual(list(posted), ["excluded_file_names"])
            self.actions.append(posted)
            self.names = posted["excluded_file_names"]
            return b""

        self.http.side_effect = qbit
        self.setup_profile("qbittorrent", sync_list=True)
        with music22.database(self.ctx) as db:
            for now in [2000000000, 2000002000]:
                clients.tick(db, self.ctx, now)
        self.assertEqual(self.names, "*.part\n*.exe")
        self.assertEqual(len(self.actions), 1)

    @patch("care24_lazy.requests.Session")
    def test_lazy_accepts_verified_plain_commands_only(self, mock):
        import care24_lazy

        get = mock.return_value.__enter__.return_value.get
        response = get.return_value.__enter__.return_value
        response.status_code = 200
        cfg = dict(
            enabled=True, dry=False, secret="sealedKEY", url="https://invalid.test"
        )
        for raw in [b"OK", b'{"Success":true}']:
            response.iter_content.return_value = [raw]
            self.assertTrue(
                care24_lazy.call(self.ctx, cfg, "queueBook", id="OL1")["Success"]
            )
        for raw in [b"<html>not allowed", b'{"Success":false}']:
            response.iter_content.return_value = [raw]
            with self.assertRaises(ValueError):
                care24_lazy.call(self.ctx, cfg, "queueBook", id="OL1")

    @patch("care24_lazy.request")
    def test_lazy_protects_issues_groups_shared_downloads_and_checks_progress(
        self, fetch
    ):
        import care24_lazy

        book = dict(
            DownloadID=self.ident,
            BookID="OL1",
            AuxInfo="eBook",
            Origin="new",
            Status="Snatched",
            NZBmode="torznab",
            Source="QBITTORRENT",
            NZBtitle="Book",
        )
        items = [
            book,
            dict(book, AuxInfo="AudioBook", BookID="OL2"),
            dict(book, DownloadID="m", AuxInfo="2026-10-01"),
        ]
        self.progress = -2

        def handle(url, args, headers):
            cmd = args["cmd"]
            if cmd == "getHistory":
                return items
            if cmd == "getDownloadProgress":
                return dict(Success=True, Data=dict(progress=self.progress))
            if cmd != "getVersion":
                self.actions.append((cmd, args["id"], args.get("type")))
            return dict(Success=True)

        fetch.side_effect = handle

        def lazy(op, **kw):
            return music22.handle("cleanup_care_plus_lazy_" + op, kw, self.ctx)

        rev = lazy("settings")["revision"]
        rev = lazy(
            "save",
            revision=rev,
            enabled=True,
            dry=False,
            confirm=True,
            url="https://invalid.test",
            key="test",
        )["revision"]
        with music22.database(self.ctx) as db:
            self.assertEqual(
                set(care24_lazy.reservations(db, self.ctx)), {self.ident, "m"}
            )
        report = lazy("preview", revision=rev)
        self.assertEqual(report["total"], 2)
        self.assertIsNone(report["rows"][1]["token"])
        token = report["rows"][0]["token"]
        self.assertEqual(report["rows"][0]["books"], 2)
        args = dict(revision=rev, token=token, confirm=True)
        with self.assertRaises(ValueError):
            lazy("search", **args)
        self.assertFalse(self.actions)
        self.progress = -1
        self.assertFalse(lazy("search", **args)["simulated"])
        self.assertEqual(
            self.actions,
            [
                ("queueBook", "OL1", None),
                ("queueBook", "OL2", "AudioBook"),
                ("searchBook", "OL1", None),
                ("searchBook", "OL2", None),
            ],
        )
        with self.assertRaises(ValueError):
            lazy("search", **args)
