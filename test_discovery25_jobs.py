from unittest.mock import Mock, patch

import discovery23_powarr as ranking
import discovery23_sources as source
import discovery25_peer as peer
import discovery25_radio as advisor
import music22
from test_discovery23 import A, B
from test_discovery23_native import Case


class Peer(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, recommendations=True))
        music22.handle(
            "discovery_save", {"source": "slskd", "url": "https://slskd", "key": "test-key"}, self.ctx
        )
        self.args = {
            "term": "Album",
            "files": 100,
            "peers": 10,
            "maxQueue": 10,
            "minRate": 0,
            "tracks": 1,
            "seconds": 10,
            "slots": 2,
            "template": "{{AlbumTitle}}; {{Artist.Name}} {{AlbumTitle}}",
            "single": "Song",
            "singer": "Artist",
            "fallback": True,
            "exact": 2,
            "priority": True,
        }
        self.names = {}

        def request(url, args, headers, data=None):
            if data:
                self.names[data["id"]] = data["searchText"]
                return {"id": data["id"]}
            ident = url.split("/")[-1]
            other = "folder" if "Song" in self.names[ident] else "other"
            items = [
                {"filename": "folder/one.mp3", "size": 7400},
                {"filename": other + "/two.mp3", "size": 8100},
            ]
            return {
                "id": ident,
                "searchText": self.names[ident],
                "isComplete": True,
                "responses": [{"username": "name", "files": items}],
            }

        self.swap(source, "request", side_effect=request)

    def test_templates_are_private_and_not_consent(self):
        def run(action, **p):
            return self.invoke("peer_batch_templates_" + action, **p)

        data = run("list")
        args = {
            "name": "Albumtitel",
            "template": self.args["template"],
            "revision": data["revision"],
            "confirm": True,
        }
        changed = run("save", **args)
        self.assertEqual(changed["rows"], {"Albumtitel": self.args["template"]})
        with self.assertRaises(ValueError):
            run("remove", **args)
        args["revision"] = changed["revision"]
        with self.assertRaises(ValueError):
            run("save", **dict(args, template="{{No}}"))
        self.assertEqual(run("remove", **args)["rows"], {})
        self.assertFalse(self.names)

    def test_group_lookup_and_fallback(self):
        proposal = self.invoke("peer_terms", **self.args)
        with self.assertRaises(ValueError):
            self.invoke("peer_batch_start", **self.args, **proposal)
        with patch.object(peer.time, "time", return_value=20000000):
            job = self.invoke("peer_batch_start", **self.args, **proposal, consent=True)
        self.assertEqual(len(job["requests"]), 2)
        self.assertEqual(job["remaining"], 1)
        with patch.object(peer.time, "time", return_value=20000100):
            self.assertTrue(self.tick())
        job = self.invoke("peer_batch_get")
        self.assertEqual(len(job["requests"]), 3)
        self.assertEqual(job["requests"][0]["count"], 0)
        self.assertEqual(len(self.names), 3)
        with patch.object(peer.time, "time", return_value=20000200):
            self.assertTrue(self.tick())
        job = self.invoke("peer_batch_get")
        self.assertIsNone(job["due"])
        out = self.invoke("peer_batch_results", revision=job["revision"], id=job["requests"][-1]["id"])
        self.assertEqual([r["priority"] for r in out["rows"]], [1, 2])
        self.assertEqual(len(self.names), 3)
        self.assertNotIn("test-key", str(job))

    def test_modes(self):
        cfg = {"tracks": 2, "exact": 9, "editions": "8,12"}
        self.assertTrue(peer.match_count(cfg, 9))
        self.assertFalse(peer.match_count(cfg, 10))
        self.assertTrue(peer.match_count(dict(cfg, count_mode="lower"), 22))
        self.assertFalse(peer.match_count(dict(cfg, count_mode="unfitting"), 22))
        self.assertTrue(peer.match_count(dict(cfg, count_mode="off"), 3))
        self.assertGreater(peer.options({"published": "2030-01-02"})["not_before"], 0)


class Scheduled(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, recommendations=True))
        music22.handle("discovery_save", {"source": "lastfm", "key": "lastfm-token"}, self.ctx)
        cfg = {
            "seeds": "Main",
            "quality": 2,
            "metadata": 3,
            "auto_buckets": "close,branching,wildcard",
            "auto_genres": "soul",
            "moods": "Ruhe=Soul,Jazz",
        }

        def read(url, args, headers):
            if args["method"] == "artist.getInfo":
                return {
                    "artist": {
                        "name": args["artist"],
                        "mbid": A if args["artist"] == "Main" else B,
                        "tags": {"tag": [{"name": "Soul"}]},
                        "stats": {"listeners": 42},
                    }
                }
            return {"similarartists": {"artist": [{"name": "Second", "match": "0.8", "mbid": B}]}}

        self.swap(ranking, "request", side_effect=read)
        original = self.api.get

        def catalogue(route, **kw):
            return {
                "artist/lookup": [{"artistName": "Second", "foreignArtistId": B}],
                "rootfolder": [{"path": "/data/music"}],
                "qualityprofile": [{"id": 2}],
                "metadataprofile": [{"id": 3}],
            }.get(route, original(route, **kw))

        self.api.get = catalogue
        self.api.call = Mock(return_value={"id": 7, "foreignArtistId": B, "monitored": False})
        self.config = cfg
        self.command("save", config=cfg)
        self.batch = self.command("discover", consent=True)

    def command(self, action, **kw):
        return self.invoke("studio_" + action, revision=self.invoke("studio_state")["revision"], **kw)

    def test_one_shot(self):
        self.assertEqual(self.batch["rows"][0]["moods"], ["Ruhe"])
        p = {"batch": self.batch["batch"]}
        self.assertTrue(
            self.command("simulate_auto", **p, config=dict(self.config, auto_sources=2))["rows"][0]["reason"]
        )
        check = self.command("suggest", **p)
        self.api.call.assert_not_called()
        with self.assertRaises(ValueError):
            self.command("schedule", **p, confirm=True, key="bad")
        self.command("schedule", **p, confirm=True, key=check["key"])
        self.ctx["media_allowed"] = lambda: False
        self.assertFalse(self.tick())
        self.api.call.assert_not_called()
        self.ctx["media_allowed"] = lambda: True
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.api.call.assert_called_once()
        data = self.command("insights")
        self.assertEqual(data["rows"][0]["added"], 1)

    def test_cancel_and_update(self):
        p = {"batch": self.batch["batch"]}
        plan = self.command("suggest", **p)
        self.command("schedule", **p, key=plan["key"], confirm=True)
        self.command("cancel", confirm=True)
        self.assertFalse(self.tick())
        self.api.call.assert_not_called()
        refreshed = self.command("update_metadata", **p, confirm=True, consent=True)
        self.assertIn("updated", refreshed["rows"][0])
        self.assertNotEqual(refreshed["batch"], self.batch["batch"])

    def test_ratio_does_not_exceed_sparse_result(self):
        options = [{"bucket": b} for b in ("wildcard", "close", "branching", "wildcard")]
        self.assertEqual(len(advisor.wildcard_cap(options, {"wild_share": 25})), 2)
        self.assertEqual(len(advisor.wildcard_cap(options, {"wild_share": 34})), 3)

    def test_preview_authorization_expiry_and_cache(self):
        import discovery25_samples as clips

        cfg = self.command("state")["config"]
        music22.handle("discovery_save", {"source": "spotify", "key": "test-key"}, self.ctx)
        self.command("save", config=cfg)
        batch = self.command("discover", consent=True)
        args = {"ids": [batch["rows"][0]["id"]], "provider": "spotify", "batch": batch["batch"]}
        valid = "https://p.scdn.co/mp3-preview/" + "0" * 24
        mock = self.swap(
            clips,
            "request",
            return_value={
                "tracks": {
                    "items": [
                        {
                            "artists": [{"name": "Second"}],
                            "name": "Safe",
                            "id": "A" * 22,
                            "preview_url": valid,
                        }
                    ]
                }
            },
        )
        with self.assertRaises(ValueError):
            self.command("samples", **args)
        result = self.command("samples", **args, consent=True)
        self.assertNotIn(valid, str(result))
        self.assertNotIn("test-key", str(result))
        self.assertIn("https://open.spotify.com/track/"+("A"*22), str(result))
        self.assertNotIn("/api/care-audio/radio/preview/", str(result))
        with music22.database(self.ctx) as db:
            self.assertNotIn(valid,str(db.get(clips.CACHE)))
        self.assertEqual(self.command("samples", **args, consent=True), result)
        mock.assert_called_once()
        with (
            music22.database(self.ctx) as db,
            patch.object(clips.time, "time", return_value=db.get(clips.DUE) + 1),
        ):
            self.assertTrue(clips.tick(db))
            self.assertEqual(db.get(clips.CACHE), {})
        for attempted in [
            "https://127.0.0.1/",
            "https://p.scdn.co@invalid.test/mp3-preview/" + "A" * 24,
            valid + "#xx",
            valid + "?proxy=1",
        ]:
            self.assertFalse(clips.locator(attempted, "preview"))
