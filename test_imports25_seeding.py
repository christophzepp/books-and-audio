"""Real store and transport shaping on local fixture paths only."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import care24_clients as clients
import imports25_seeding as cleaner
import music22
import music_audio as audio


class Seeding(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = dict(root=self.home, media_allowed=lambda: True, notify=Mock(), unseal=lambda _: "test")
        self.db = self.enterContext(music22.database(self.ctx))
        self.target = self.home / "library"
        self.source = self.home / "incoming"
        self.target.mkdir()
        (self.source / "Disc").mkdir(parents=True)
        self.enterContext(patch.object(music22, "DOWNLOADS", self.source))
        self.enterContext(patch.object(music22, "LIBRARY", self.target))
        (self.source / "Disc/a.flac").write_bytes(b"fixture")
        (self.target / "album.flac").write_bytes(b"fixture")
        self.ident = "b" * 40
        self.transfer = dict(
            hashString=self.ident,
            name="Disc",
            downloadDir="/files",
            labels=["keep", "music"],
            error=0,
            status=6,
            secondsSeeding=4000,
            uploadRatio=0.1,
            percentDone=1,
            isPrivate=False,
            trackerStats=[],
            downloadedEver=20,
            addedDate=1,
            peersSendingToUs=0,
        )
        self.calls = []
        self.enterContext(patch("music_clients.Session.fetch", side_effect=self.transport))
        self.lidarr = self.enterContext(patch.object(cleaner, "Lidarr")).return_value
        self.lidarr.queue.return_value = []
        self.lidarr.verify.return_value = True
        self.configure("transmission")
        self.time = 2000000000

    def configure(self, kind):
        cfg = dict(
            kind=kind,
            category="music",
            seed_hours=3,
            seed_ratio=2,
            prefix="/files",
            url="https://invalid.test",
            secret="sealed",
            user="qa",
        )
        self.db.put("clients", {"demo": cfg})
        self.db.config.update(
            enabled=True,
            source="demo",
            client="demo",
            source_profile=cfg,
            inbox="/in",
            library="/lib",
            stage="/stage",
            gate_confirmed=True,
            sole_owner=True,
            quiet=0,
        )
        self.current = clients.handle(self.db, self.ctx, "load", dict(name="demo"))

    def transport(self, route, **p):
        if route == "/transmission/rpc":
            method = p["json"]["method"]
            if method == "torrent-get":
                return dict(result="success", arguments=dict(torrents=[self.transfer]))
            self.calls.append(p["json"])
            return dict(result="success")
        if route.endswith("/info"):
            return [
                dict(
                    hash=self.ident,
                    category="music",
                    content_path="/files/Disc",
                    name="Disc",
                    state="uploading",
                    progress=1,
                    tags="keep",
                    private=False,
                    ratio=0.4,
                    seeding_time=1,
                    added_on=1,
                )
            ]
        if not route.endswith("/login"):
            self.calls.append((route, p["data"]))
        return b"Ok."

    def save(self, confirm=True, **changes):
        settings = dict(
            self.current["options"],
            enabled=True,
            dry=False,
            completed=True,
            cleaner_seed=True,
            minutes=1,
            seed_tag="lidarr-cleaner",
        )
        settings.update(changes)
        self.current = clients.handle(
            self.db,
            self.ctx,
            "save",
            dict(
                name="demo",
                options=settings,
                revision=self.current["revision"],
                confirm=True,
                delete_confirm=confirm,
            ),
        )

    def scheduled(self):
        self.time += 60
        return clients.review(
            self.db, self.ctx, "demo", "auto", dict(revision=self.current["revision"]), self.time
        )

    def test_existing_labels_and_qbit_tag(self):
        self.save()
        self.scheduled()
        self.assertEqual(
            self.calls,
            [
                dict(
                    method="torrent-set",
                    arguments=dict(ids=[self.ident], labels=["keep", "music", "lidarr-cleaner"]),
                )
            ],
        )
        self.calls.clear()
        self.configure("qbittorrent")
        self.save()
        self.scheduled()
        self.assertEqual(
            self.calls, [("/api/v2/torrents/addTags", dict(hashes=self.ident, tags="lidarr-cleaner"))]
        )

    def test_queue_and_missing_identity(self):
        self.save()
        for row in (
            {"downloadId": self.ident.upper()},
            {},
            {"downloadId": "unrelated", "outputPath": "/in/Disc"},
        ):
            self.lidarr.queue.return_value = [row]
            self.assertFalse(self.scheduled()["rows"][0]["actions"])
        self.assertFalse(self.calls)

    def prepare(self):
        self.transfer.update(status=0, uploadRatio=3)
        self.save(purge_completed=True, seed_remove=True, seed_wait=1)
        item = dict(
            id="demo",
            config=audio.digest(self.db.config),
            row=dict(
                downloadId=self.ident, outputPath="/in/Disc", downloadClient="demo", protocol="torrent"
            ),
            input_snapshot=audio.digest(audio.inventory(self.source, Path("Disc"), self.db.config)),
            receipt={"42": {"id": 3, "path": "/lib/album.flac"}},
            plan=dict(actions=[dict(file="a.flac", track=42)]),
        )
        self.db.save(item, "verified", "test")

    def test_ratio_or_duration_with_second_check(self):
        self.prepare()
        self.assertIn("Zweitprüfung", self.scheduled()["rows"][0]["reason"])
        self.assertFalse(self.calls)
        self.scheduled()
        self.assertEqual(
            self.calls,
            [dict(method="torrent-remove", arguments={"ids": [self.ident], "delete-local-data": True})],
        )
        self.scheduled()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(
            cleaner.goal(
                dict(seconds=10800, ratio=0), cleaner.profile_rule({"seed_hours": 3, "seed_ratio": 2})
            ),
            cleaner.TIME,
        )

    def test_receipt_paths_hold_and_protection(self):
        self.prepare()
        self.scheduled()
        self.lidarr.verify.return_value = False
        self.scheduled()
        self.lidarr.verify.return_value = True
        self.transfer.update(isPrivate=True)
        self.scheduled()
        self.transfer.update(isPrivate=False)
        (self.source / "Disc/b.flac").hardlink_to(self.target / "album.flac")
        self.scheduled()
        self.assertFalse(self.calls)

    def test_missing_delete_authority_and_disabled_targets(self):
        with self.assertRaises(audio.Review):
            self.save(False, purge_completed=True, seed_remove=True)
        rule = cleaner.profile_rule(dict(seed_ratio=0, seed_hours=0))
        self.assertNotIn(cleaner.goal(dict(ratio=100, seconds=99999), rule), clients.FINISHED)

    def test_partial_album_with_verified_receipt_is_not_disposable(self):
        (self.source / "Disc/bonus.mp3").write_bytes(b"fixture")
        self.prepare()
        for _ in range(3):
            self.scheduled()
        self.assertFalse(self.calls)
