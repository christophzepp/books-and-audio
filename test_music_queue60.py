"""Reconcile failed grabs without trusting model answers, labels, or stale proofs."""

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import music22
import music_queue60 as q
from music_audio import Review, digest


def track(**kw):
    return dict(
        dict(
            tid=11,
            title="Blue",
            tart=None,
            artist="Band",
            rec="rec",
            file=0,
            edition="Songs",
            album="Songs",
            ms=180000,
            active=1,
            state="Official",
            am=1,
            artist_active=1,
            ft="ft",
            rel="rel",
            arid=2,
            aid=3,
            rid=4,
            gid="gid",
            artid="artist",
            disc=1,
            pos="1",
        ),
        **kw,
    )


def source(pos="1", **tags):
    return dict(
        path=pos + ".flac",
        tags=dict(
            dict(title="Blue", album="Songs", artist="Band", tracknumber=pos), **tags
        ),
        ms=180000,
        pcm="proof",
    )


class Queue60(unittest.TestCase):
    def test_strict_identity(self):
        hint = dict(
            status="ok",
            title="Blue",
            artist="Band",
            confidence=98,
            confirmed_aliases=["Band"],
        )

        def choose(e, **t):
            return q._choice(e, hint, [track(**t)], [], 2000)[0]

        self.assertEqual(choose(source()), "candidate")
        for change in (
            dict(pos="8"),
            dict(artist="Different"),
            dict(album="Wrong"),
            dict(discnumber="7"),
            dict(musicbrainz_trackid="other"),
            dict(title="Blue (Remix)"),
        ):
            self.assertEqual(choose(source(**change)), "no_slot", change)
        for t in (
            dict(state="Bootleg"),
            dict(active=0),
            dict(am=0),
            dict(artist_active=0),
            dict(ms=182001),
        ):
            self.assertEqual(choose(source(), **t), "no_slot")
        self.assertEqual(choose(source(), occupied=True), "present")
        self.assertEqual(choose(source(), file=3), "present")
        self.assertEqual(
            q._choice(source(), {}, [track(), track(tid=2)], [], 2000)[0], "ambiguous"
        )
        self.assertEqual(
            q._choice(source(), {}, [track()], ["blue"], 2000)[0], "excluded"
        )
        self.assertEqual(
            q._choice(
                source(),
                dict(acoustic=dict(recordings=["A", "B"])),
                [track()],
                [],
                2000,
            )[0],
            "conflict",
        )

    def test_order_and_pcm(self):
        a, b, c = source(), source("2"), source("3", title="Green")
        c["pcm"] = "other"
        pairs = [(x, {}) for x in (a, b, c)]
        self.assertEqual(q.offset(c, pairs), 1)
        self.assertEqual(q.offset(c, pairs[1:]), 0)
        self.assertEqual(
            q._choice(
                c, {}, [track(pos="2", title="Green")], [], 2000, q.offset(c, pairs)
            )[0],
            "candidate",
        )

        def merge():
            return [
                d["status"]
                for d in q.consolidate(
                    [dict(entry=x, status="candidate", target=track()) for x in [a, b]]
                )
            ]

        self.assertEqual(merge(), ["candidate", "duplicate"])
        b["pcm"] = "different"
        self.assertEqual(q.offset(c, pairs), 0)
        self.assertEqual(merge(), ["collision", "collision"])

    def test_live_schema_and_other_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lidarr.db"
            db = sqlite3.connect(path)
            db.executescript("""
            CREATE TABLE Tracks(Id,ForeignTrackId,ForeignRecordingId,Title,TrackFileId,Duration,MediumNumber,TrackNumber,AbsoluteTrackNumber,AlbumReleaseId,ArtistMetadataId);
            INSERT INTO Tracks VALUES(11,'ft','rec','Blue',0,180000,1,'1',1,4,7);
            CREATE TABLE AlbumReleases(Id,ForeignReleaseId,Status,Monitored,TrackCount,AlbumId,Title);
            INSERT INTO AlbumReleases VALUES(4,'rel','Official',1,2,3,'Songs');
            CREATE TABLE Albums(Id,ForeignAlbumId,Title,AlbumType,Monitored,AnyReleaseOk,ArtistMetadataId);
            INSERT INTO Albums VALUES(3,'gid','Songs','Album',1,0,7);
            CREATE TABLE Artists(Id,ArtistMetadataId,Monitored);
            INSERT INTO Artists VALUES(2,7,1);
            CREATE TABLE ArtistMetadata(Id,Name,ForeignArtistId);
            INSERT INTO ArtistMetadata VALUES(7,'Band','artist');
            """)
            self.assertEqual(
                q.resolve([(source(), {})], path, [], 2000)[0]["status"], "candidate"
            )
            db.execute(
                "INSERT INTO Tracks VALUES(13,'f2','rec','Alias',5,144000,1,'1',1,5,7)"
            )
            db.commit()
            self.assertEqual(
                q.resolve([(source(), {})], path, [], 2000)[0]["status"], "present"
            )
            db.close()

    def test_rejection_allowlist(self):
        row = dict(outputPath="/in", downloadId="123")
        item = dict(path="/in/a.flac", downloadId="123", size=7)

        def permitted(reason, block=False, **kw):
            return q.mapping_only(
                [dict(dict(item, rejections=[dict(reason=reason)]), **kw)],
                dict(incoming=["a.flac"], policy_block=block),
                row,
                {"a.flac": [1, 1, 7]},
                [],
            )

        self.assertTrue(permitted("Has unmatched tracks"))
        self.assertFalse(permitted("Has unmatched tracks", True))
        self.assertFalse(permitted("Has unmatched tracks", size=8))
        self.assertFalse(permitted("Has unmatched tracks", downloadId="wrong"))
        self.assertFalse(permitted("Quality not allowed"))
        self.assertFalse(permitted("Unknown reason"))

    def test_ownership(self):
        raw = dict(downloadId="id", outputPath="/in/test", albumId=3)
        row = music22.queue_record(raw)
        q._free([raw], row, track())
        for other in (
            raw,
            dict(albumId=3),
            dict(albumId=6, outputPath="/in"),
            dict(albumId=None),
        ):
            with self.assertRaises(Review):
                q._free([raw, other], row, track())

    def test_retry_and_pending(self):
        cfg = dict(url="test", client="sab")
        db = SimpleNamespace(config=cfg)
        row = dict(
            downloadId="id",
            downloadClient="sab",
            albumId=3,
            artistId=2,
            status="completed",
            sizeleft=0,
            trackedDownloadState="importFailed",
            protocol="usenet",
        )
        job = dict(
            id=music22.identity(cfg, row), status="new", config=digest(cfg), row=row
        )
        self.assertTrue(q.eligible(db, job))
        self.assertTrue(q.eligible(db, dict(job, status="retry", next=1)))
        for change in (
            dict(status="review"),
            dict(status="retry", next=time.time() + 180),
            dict(status="sent"),
            dict(plan={"policy_block": True}),
            dict(work="staging"),
            dict(config="different"),
        ):
            self.assertFalse(q.eligible(db, dict(job, **change)))

    def test_partial_apply_never_retires_parent_or_resends(self):
        db = Mock()
        db.get.side_effect = lambda k, d=None: d
        db.pending.return_value = 0
        items = [
            dict(status="candidate", target=track(), entry=source(), recognition={}),
            dict(status="no_slot", target=None, entry=source("2"), recognition={}),
        ]
        with (
            patch.object(q, "analyze", return_value=({}, items, "origin")),
            patch(
                "music_import52.import_one", return_value=dict(state="verified", fid=10)
            ) as send,
            patch.object(q.pipeline, "_new", return_value={}),
            patch.object(q.pipeline, "_store"),
        ):
            job = dict(row=dict(title="test"), id="id")
            result = q.execute(db, None, {}, job, apply=True)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(result[0]["receipt"], dict(fid=10))
            self.assertEqual(db.save.call_args.args[1], "review")
            self.assertEqual(job["queueResult60"][1]["state"], "no_slot")
            self.assertNotIn("command", job)
