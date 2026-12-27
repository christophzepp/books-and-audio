"""Exercise queue actions and resumable music review in the real SQLite store."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import care23_clients
import care24_clients
import music22
from music_audio import digest


class Clients(unittest.TestCase):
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
        with music22.database(self.ctx) as db:
            db.put(
                "clients",
                {
                    "qa": dict(
                        kind="qbittorrent",
                        category="music",
                        url="https://qbit",
                        secret="sealedKEY",
                        user="qa",
                    )
                },
            )
        self.row = dict(
            hash="a" * 40,
            category="music",
            content_path="/t/demo",
            name="Demo",
            state="stalledDL",
            num_complete=0,
            ratio=0,
            progress=0.1,
            tags="unverified",
            private=False,
            seeding_time=0,
            added_on=1,
        )
        self.files = [
            dict(name="Demo/example.exe", index=0, priority=1, progress=0),
            dict(name="Demo/example.flac", index=1, priority=1, progress=0),
        ]
        self.actions = []
        fetch = patch("music_clients.Session.fetch", side_effect=self.http)
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)
        self.clock = patch("care24_clients.time.time", return_value=2000000000)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)

    def http(self, route, **p):
        endpoint = route.split("/")[-1]
        if endpoint == "login":
            return b"Ok."
        if endpoint == "files":
            return self.files
        if endpoint == "info":
            return [self.row]
        if endpoint == "version":
            return b"v5.0"
        self.actions.append((endpoint, p["data"]))
        return b"Ok."

    def call(self, op, **kw):
        return music22.handle(
            "cleanup_care_plus_client_" + op, dict(name="qa", **kw), self.ctx
        )

    @patch("music_metadata.stage")
    def test_inbox_requires_all_identities_readback_and_test_import(self, stage):
        import care24_inbox as inbox
        import hashlib

        stage.return_value = self.root
        ident = "b" * 32
        (self.root / ident).mkdir()
        (self.root / ident / "source.mp3").write_bytes(b"mp3")
        tags = dict(
            artist="Artist",
            album="Record",
            title="Song",
            tracknumber="1",
            musicbrainz_albumid="release",
            musicbrainz_releasetrackid="release-track",
            musicbrainz_trackid="recording",
        )
        row = dict(
            id=ident,
            status="inspected",
            proof=dict(tags=tags),
            preview="p",
            hash=hashlib.sha256(b"mp3").hexdigest(),
            name="Song.mp3",
            size=3,
            ext=".mp3",
        )
        with music22.database(self.ctx) as db:
            db.config.update(enabled=True, sole_owner=True, gate_confirmed=True)
            db.put("auto", True)
            db.put("audio-entry:" + ident, row)
            opts = dict(inbox.DEFAULT, mode="auto", threshold=85)
            target = dict(
                path=f"{db.config['stage']}/{ident}/source.mp3",
                size=3,
                artist=dict(id=10),
                album=dict(id=11),
                tracks=[dict(id=12)],
            )
            with (
                patch("music22.Lidarr.get", return_value=[target]),
                patch(
                    "music_metadata.handle",
                    return_value=dict(actions=[dict(tags=tags)], revision="p"),
                ),
            ):
                self.assertEqual(
                    inbox.preview(db, self.ctx, row, opts)["state"], "review"
                )
                db.put("tested", digest(db.config))
                partial = dict(row, proof=dict(tags=dict(tags, musicbrainz_trackid="")))
                self.assertEqual(
                    inbox.preview(db, self.ctx, partial, opts)["state"], "review"
                )
                self.assertFalse(db.get("batch"))
                self.assertEqual(
                    inbox.preview(db, self.ctx, row, opts)["state"], "queued"
                )
                self.assertEqual(db.get("batch")[0]["proposal"]["track"], 12)
                with self.assertRaises(ValueError):
                    inbox.preview(db, self.ctx, row, opts)
                self.assertEqual(len(db.get("batch")), 1)

    @patch("music_metadata.stage")
    def test_inbox_rules_and_upload(self, stage):
        import care24_inbox as inbox

        stage.return_value = self.root
        with music22.database(self.ctx) as db:
            db.put("config", dict(enabled=True))

        def action(op, **kw):
            return music22.handle("cleanup_care_plus_inbox_" + op, kw, self.ctx)

        opts = action("list")["folders"]["Uploads"]
        settings = dict(opts["options"], hide=["ignore*"], mode="auto", delay=60)
        args = dict(folder="Uploads", options=settings, revision=opts["revision"])
        with self.assertRaises(ValueError):
            action("save", **args)
        action("save", **args, confirm=True)
        file = dict(folder="Uploads", name="a.flac", size=2)
        for bad in (dict(file, folder="../a"), dict(file, name="ignore.mp3")):
            with self.assertRaises(ValueError):
                action("start", **bad)
        item = action("start", **file)
        self.assertEqual(action("resume", **file), dict(id=item["id"], bytes=0))
        self.assertFalse(action("resume", **dict(file, folder="Other")))
        result = action("list")["folders"]["Uploads"]
        self.assertEqual(result["count"], 1)
        with (
            music22.database(self.ctx) as db,
            patch(
                "care24_inbox.preview", return_value=dict(state="preview")
            ) as preview,
        ):
            key = "audio-entry:" + item["id"]
            db.put(key, dict(db.get(key), status="inspected", inspected24=1000))
            inbox.tick(db, self.ctx, 1059)
            preview.assert_not_called()
            inbox.tick(db, self.ctx, 1060)
            inbox.tick(db, self.ctx, 1120)
            preview.assert_called_once()
            self.assertFalse(db.get("care24.inbox.pending"))

    def save(self, **params):
        loaded = self.call("load")
        options = dict(loaded["options"], **dict(dict(enabled=True), **params))
        saved = self.call(
            "save", revision=loaded["revision"], confirm=True, options=options
        )
        return saved["revision"]

    def test_dead_torrent_tag_automatic_once_and_reset_on_progress(self):
        self.save(dry=False, dead=True, dead_strikes=2, minutes=1, auto_tag=True)
        for i in range(3):
            with music22.database(self.ctx) as db:
                care24_clients.tick(db, self.ctx, self.now.return_value)
            self.now.return_value += 60
        self.assertEqual(
            self.actions, [("addTags", {"hashes": "a" * 40, "tags": "dead"})]
        )
        self.assertEqual(self.call("load")["report"]["rows"][0]["strikes"], 3)
        self.row.update(num_complete=2)
        with patch.object(care24_clients, "health", return_value=0):
            report = self.call("preview", revision=self.call("load")["revision"])
        self.assertNotIn("strikes", report["rows"][0])

    def test_unknown_private_and_changed_manifest_are_protected(self):
        rev = self.save(dry=False, mode="deny", patterns=["*.exe"])
        report = self.call("preview", revision=rev)
        entry = report["rows"][0]
        self.assertEqual(entry["blocked"], 1)
        approval = dict(
            revision=rev,
            stamp=entry["actions"]["skip"],
            cursor=report["from_cursor"],
            confirm=True,
        )
        self.files[0]["progress"] = 0.1
        with self.assertRaises(ValueError):
            self.call("apply", **approval)
        self.files[0]["progress"] = 0
        self.row.pop("private")
        with self.assertRaises(ValueError):
            self.call("apply", **approval)
        self.row["private"] = False
        self.call("apply", **approval)
        self.assertEqual(
            self.actions, [("filePrio", dict(hash="a" * 40, id="0", priority=0))]
        )
        with self.assertRaises(ValueError):
            self.call("apply", **approval)

    def test_remove_all_skipped_keeps_files_and_requires_live_consent(self):
        for f in self.files:
            f["priority"] = 0
        rev = self.save(dry=False, mode="deny", patterns=["*.exe"])
        report = self.call("preview", revision=rev)
        stamp = report["rows"][0]["actions"]["detach"]
        self.assertFalse(self.actions)
        self.call(
            "apply",
            revision=rev,
            stamp=stamp,
            cursor=report["from_cursor"],
            confirm=True,
        )
        self.assertEqual(
            self.actions, [("delete", dict(hashes="a" * 40, deleteFiles="false"))]
        )

    def test_seed_threshold_and_pause(self):
        rules = music22.handle("cleanup_care_seed_rules", dict(name="qa"), self.ctx)
        music22.handle(
            "cleanup_care_seed_save",
            dict(
                name="qa",
                revision=rules["revision"],
                priority=1,
                rule="Test",
                privacyType="Public",
                minSeedTime=1,
                maxSeedTime=-1,
                maxRatio=2,
                minSeeders=0,
                maxInactiveDays=-1,
                categories=["music", "live"],
            ),
            self.ctx,
        )
        self.row.update(
            progress=1, ratio=2, seeding_time=3600, state="uploading", category="live"
        )
        self.save(
            dry=False, completed=True, auto_pause=True, categories=["music", "live"]
        )
        with music22.database(self.ctx) as db:
            care24_clients.tick(db, self.ctx, self.now.return_value)
        self.assertEqual(self.actions, [("stop", dict(hashes="a" * 40))])

    def test_utorrent_file_parser_matches_hash(self):
        session = Mock()
        key = "c" * 40
        session.fetch.side_effect = [
            b'<div id="token">test</div>',
            {"files": [key, [["x.mp3", 42, 3, 1]]]},
        ]
        self.assertEqual(
            care23_clients.files(session, "utorrent", key),
            [dict(name="x.mp3", size=42, downloaded=3, priority=1, index=0)],
        )
        session.fetch.side_effect = [
            b'<div id="token">test</div>',
            {"files": ["other", [["x.mp3", 42, 3, 1]]]},
        ]
        with self.assertRaises(ValueError):
            care23_clients.files(session, "utorrent", key)

    def test_album_review_is_persistent_and_transactional(self):
        ids = ["a" * 32, "b" * 32]
        with music22.database(self.ctx) as db:
            db.put("config", dict(enabled=True))
            for i in ids:
                db.put(
                    "audio-entry:" + i,
                    dict(id=i, hash="proof" + i, name=i, status="inspected"),
                )

        def call(op, **kw):
            return music22.handle("cleanup_care_plus_review_" + op, kw, self.ctx)

        mapping = dict(zip(ids, [1, 2]))
        entries = [
            dict(id=i, name=i, duplicate=False, choices=[dict(track=t)])
            for i, t in mapping.items()
        ]
        with patch(
            "care23_candidates.compare",
            return_value=(
                dict(reference="match", entries=entries, artist="A", album="B"),
            ),
        ):
            saved = call(
                "save", reference="match", artist=31, album=81, mapping=mapping, ids=ids
            )
        session = saved["session"]

        def preview(db, api, ctx, op, p):
            self.assertEqual(op, "preview")
            row = db.get("audio-entry:" + p["id"])
            row["preview"] = "current"
            db.put("audio-entry:" + p["id"], row)
            return dict(
                revision="current",
                actions=[
                    dict(tags=dict(artist="A", album="B", title="Song", tracknumber=1))
                ],
            )

        with patch("music_metadata.handle", side_effect=preview):
            for i in ids:
                call("preview", id=i, session=session)
        with music22.database(self.ctx) as db:
            db.put("tested", digest(db.config))
        with self.assertRaises(ValueError):
            call(
                "submit",
                session=session,
                approved=dict(zip(ids, ["current", "stale"])),
                confirm=True,
            )
        with music22.database(self.ctx) as db:
            self.assertFalse(db.get("batch"))
        result = call(
            "submit",
            session=session,
            approved=dict.fromkeys(ids, "current"),
            confirm=True,
        )
        self.assertEqual([r["state"] for r in result["rows"]], ["waiting", "waiting"])
        self.assertEqual(call("list")["rows"], [result])
        call("drop", session=session, confirm=True)
        with music22.database(self.ctx) as db:
            self.assertEqual(len(db.get("batch")), 2)
