import unittest
from unittest.mock import patch

import discovery23_lists as lists
import discovery23_sources as sources
import music22
import music_discovery as discovery
import test_music_discovery as original


class Scheduling(unittest.TestCase):
    def setUp(self):
        basis = original.Discovery()
        self.addCleanup(basis.doCleanups)
        basis.setUp()
        self.ctx = basis.ctx
        self.invoke = basis.invoke
        self.api = original.Catalogue()
        self.enterContext(patch.object(discovery, "Lidarr", return_value=self.api))

    def tick(self):
        with music22.database(self.ctx) as db:
            return discovery.transfer_tick(db, self.api, self.ctx)

    def test_only_named_album_after_recheck(self):
        self.invoke(
            "save", source="radarr", url="https://owner", key="test", cache_dir="films", cache_hours=42
        )
        item = {"id": 8, "title": "Album"}
        group = {
            "id": original.ALBUM,
            "title": "Album OST",
            "primary-type": "Album",
            "secondary-types": ["Soundtrack"],
        }
        with patch.object(discovery, "request", return_value=[item]):
            batch = self.invoke("fetch", source="radarr", query="Album")
        args = {
            "batch": batch["batch"],
            "ids": [batch["rows"][0]["id"]],
            "strong": True,
            "id": original.ALBUM,
            "consent": True,
            "quality": 4,
            "metadata": 7,
        }
        with (
            patch.object(sources, "request", return_value={"releases": [{"release-group": group}]}),
            patch.object(discovery, "request", return_value=item),
        ):
            review = self.invoke("score_preview", **args)
            with self.assertRaises(ValueError):
                self.invoke("score_schedule", key=review["key"], **args)
            self.invoke("score_schedule", key=review["key"], confirm=True, **args)
            self.assertFalse(self.api.writes)
            with music22.database(self.ctx) as db:
                db.put("mbLast", 0)
            self.assertTrue(self.tick())
            self.assertEqual(len(self.api.writes), 1)
            self.assertFalse(self.api.writes[0][1]["monitored"])
            self.assertIn("Lidarr aufgenommen", self.invoke("score_list")["rows"][0]["status"])
            self.assertFalse(self.tick())

    def test_spotify_skip_private_cache(self):
        self.invoke("save", source="spotify", key="private")
        state = self.invoke(
            "lists_save",
            source="spotify",
            mode="default",
            query="ListID",
            consent=True,
            hours=1,
            limit=4,
            skip=True,
            cache_days=5,
            cache_dir="spotify",
        )
        row = state["rows"][0]
        with patch.object(
            discovery,
            "request",
            return_value={
                "items": [{"item": {"name": "Track", "artists": [{"name": "A"}], "id": 15, "type": "track"}}]
            },
        ) as remote:
            self.assertTrue(self.tick())
            with music22.database(self.ctx) as db:
                saved = db.get(lists.WATCH)
                saved[row["id"]]["at"] -= 3700
                lists.persist(db, saved)
            self.assertTrue(self.tick())
            self.assertEqual(remote.call_count, 1)
        opened = self.invoke(
            "lists_open", id=row["id"], revision=self.invoke("lists_list")["revision"], latest=True
        )
        self.assertEqual(opened["rows"][0]["title"], "Track")

    def test_lastfm_per_seed_ranking(self):
        self.invoke("save", source="lastfm", key="private")
        self.invoke(
            "lists_save",
            source="lastfm",
            mode="top_artists",
            query="user",
            consent=True,
            hours=2,
            limit=2,
            per_seed=2,
        )
        with patch.object(
            discovery,
            "request",
            side_effect=[
                {"topartists": {"artist": [{"name": "A"}, {"name": "B"}]}},
                {"similarartists": {"artist": [{"name": "C"}, {"name": "D"}]}},
                {"similarartists": {"artist": [{"name": "D"}, {"name": "E"}]}},
            ],
        ):
            self.assertTrue(self.tick())
        state = self.invoke("lists_list")
        items = self.invoke("lists_open", revision=state["revision"], id=state["rows"][0]["id"])
        self.assertEqual([x["title"] for x in items["rows"]], ["D", "C", "E"])

    def test_listenbrainz_cf_never_transmits_user_to_mb(self):
        self.invoke("save", source="listenbrainz", key="private")
        self.invoke(
            "lists_save",
            source="listenbrainz",
            mode="recommendations",
            query="example",
            consent=True,
            hours=5,
            limit=100,
            resolve=True,
        )
        with patch.object(
            discovery,
            "request",
            side_effect=[
                {"payload": {"mbids": [{"recording_mbid": original.ALBUM}]}},
                {"recordings": [{"id": original.ALBUM, "title": "Song", "artist-credit": [{"name": "A"}]}]},
            ],
        ) as remote:
            self.assertTrue(self.tick())
            self.assertNotIn("private", str(remote.call_args))
            self.assertNotIn("example", str(remote.call_args))
        state = self.invoke("lists_list")
        items = self.invoke("lists_open", revision=state["revision"], id=state["rows"][0]["id"])
        self.assertEqual(items["rows"][0]["title"], "Song")
