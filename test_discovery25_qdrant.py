"""Offline simulation of metadata-only Qdrant full_sync on a mixed collection."""

import copy
import time
from unittest.mock import Mock, patch

import discovery25_qdrant as full
import discovery25_vectors as vectors
import music22
from test_discovery23 import A, B
from test_discovery23_native import Case


class Sync(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, recommendations=True))
        for name, scope in [("qdrant", "collection"), ("lastfm", ""), ("plex", "7")]:
            music22.handle(
                "discovery_save",
                {"source": name, "url": "https://" + name, "scope": scope, "key": name + "-secret"},
                self.ctx,
            )
        self.revision = self.invoke("studio_state")["revision"]
        self.revision = self.invoke("studio_save", config={"lastfm": "me"}, revision=self.revision)[
            "revision"
        ]
        self.artist = self.api.items[0]["artist"]
        self.artist.update(statistics={"percentOfTracks": 80.0}, genres=["Rock", "Relax"])
        self.bodies = []
        self.page = 64
        self.payload = {
            "artist_name": "Artist",
            "musicbrainz_id": A,
            "managed_by": "books-and-audio",
            "is_monitored_lidarr": False,
            "genres": ["Happy"],
            "custom": "foreign field",
        }
        self.points = [{"id": vectors.point(A), "payload": self.payload}]
        self.req = self.swap(full, "request", side_effect=self.read)
        self.swap(full.time, "sleep")

    def read(self, url, params, headers, data=None):
        if url.startswith("https://plex/"):
            self.assertEqual(headers["X-Plex-Token"], "plex-secret")
            return {
                "MediaContainer": {
                    "totalSize": 1,
                    "Metadata": [{"type": "artist", "title": "Artist", "librarySectionID": 7}],
                }
            }
        if url.startswith("https://ws.audioscrobbler.com/"):
            self.assertEqual(params["user"], "me")
            self.assertEqual(params["api_key"], "lastfm-secret")
            return {"topartists": {"artist": [{"name": "Artist", "playcount": "210", "mbid": A}]}}
        if url.startswith("https://musicbrainz.org/"):
            self.assertTrue(url.endswith(A))
            self.assertNotIn("api-key", headers)
            return {"id": A, "life-span": {"begin": "1998"}}
        self.assertEqual(headers["api-key"], "qdrant-secret")
        self.assertTrue(url.startswith("https://qdrant/collections/collection/points"))
        if url.endswith("/scroll"):
            self.assertFalse(data["with_vector"])
            off = data.get("offset", 0)
            rows = self.points[off : off + self.page]
            return {
                "result": {
                    "points": copy.deepcopy(rows),
                    "next_page_offset": off + self.page if off + self.page < len(self.points) else None,
                }
            }
        if url.endswith("/points"):
            self.assertFalse(data["with_vector"])
            return {"result": [copy.deepcopy(item) for item in self.points if item["id"] in data["ids"]]}
        self.assertTrue(url.endswith("/points/payload"))
        self.assertEqual(params["wait"], "true")
        self.bodies.append(data)
        for item in self.points:
            rec = item["payload"]
            if data["filter"] == vectors.owner_filter(rec["musicbrainz_id"], "managed_by" not in rec):
                rec.update(data["payload"])
        return {"result": {"status": "completed"}}

    def call(self, mode="preview", prior=None, **kwargs):
        if prior:
            kwargs.setdefault("token", prior["token"])
        if mode == "preview":
            kwargs.setdefault("consent", True)
        return self.invoke("studio_full_sync", mode=mode, revision=self.revision, **kwargs)

    def test_scoped_preview_refuses_unconsented_execution(self):
        with self.assertRaises(ValueError):
            self.call(consent=False, plex=True, lastfm=True)
        self.assertFalse(self.req.called)
        preview = self.call()
        self.assertEqual(preview["changes"], 1)
        self.assertEqual(preview["phase"], "ready")
        self.assertNotIn("secret", str(preview))
        self.assertNotIn("foreign field", str(preview))
        self.assertNotIn(A, str(preview))
        with self.assertRaises(ValueError):
            self.call("apply", preview)
        with self.assertRaises(ValueError):
            self.call("apply", preview, confirm=True, token="old")
        self.assertEqual(self.call("status"), preview)
        self.assertEqual(self.req.call_count, 1)
        self.assertEqual(self.bodies, [])
        result = self.call("apply", preview, confirm=True)
        self.assertEqual(result["written"], 1)
        self.assertTrue(self.payload["is_monitored_lidarr"])
        self.assertEqual(self.payload["plex_fulfillment"], "partial")
        self.assertEqual(self.payload["mood_tags"], ["Happy", "Relax"])
        self.assertEqual(self.payload["custom"], "foreign field")
        self.assertNotIn("in_plex", self.payload)
        self.assertNotIn("total_plays_global", self.payload)
        self.assertNotIn("era", self.payload)
        self.assertEqual(self.call()["unchanged"], 1)
        self.assertEqual(len(self.bodies), 1)
        with self.assertRaises(ValueError):
            self.call("apply", preview, confirm=True)

    def test_artist_info_uses_explicit_permissions_and_no_unnecessary_updates(self):
        p = self.call(plex=True, lastfm=True, era=True)
        self.assertIn("in_plex", p["rows"][0]["fields"])
        self.assertEqual(p["eras"], 1)
        self.call("apply", p, confirm=True)
        self.assertTrue(self.payload["in_plex"])
        self.assertEqual(self.payload["era"], "1990s")
        self.assertEqual(self.payload["total_plays_global"], 210)
        self.payload["total_plays_global"] = 211
        self.assertEqual(self.call(plex=True, lastfm=True, era=True)["changes"], 0)
        self.artist.update(monitored=False, genres=["Ambient"], statistics={"percentOfTracks": 100})
        p = self.call()
        self.call("apply", p, confirm=True)
        self.assertEqual(self.payload["plex_fulfillment"], "complete")
        self.assertFalse(self.payload["is_monitored_lidarr"])
        self.assertEqual(self.payload["genres"], ["Happy", "Ambient"])
        self.assertTrue(self.payload["in_plex"])

    def test_owned_legacy_protected_and_third_party(self):
        del self.payload["managed_by"]
        self.page = 1
        self.points.extend(
            [
                {
                    "id": vectors.point(B),
                    "payload": dict(self.payload, musicbrainz_id=B, managed_by="external"),
                },
                {"id": "unrelated", "payload": dict(self.payload, musicbrainz_id=B)},
            ]
        )
        p = self.call(retire=True)
        while p["phase"] == "scan":
            p = self.call("next", p)
        self.assertEqual((p["skipped"], p["changes"]), (3, 0))
        p = self.call(legacy=True, retire=True)
        while p["phase"] == "scan":
            p = self.call("next", p)
        self.assertEqual((p["skipped"], p["changes"], p["claimed"]), (2, 1, 1))
        with self.assertRaises(ValueError):
            self.call("apply", p, confirm=True)
        self.assertFalse(self.bodies)
        self.call("apply", p, confirm=True, claim=True)
        self.assertEqual(self.payload["managed_by"], "books-and-audio")
        self.assertEqual(self.points[1]["payload"]["managed_by"], "external")
        self.assertEqual(self.bodies[0]["filter"], vectors.owner_filter(A, True))
        self.artist["tags"] = [8]
        p = self.call(legacy=True, retire=True)
        self.assertEqual(p["skipped"], 1)

    def test_old_own_points_no_local_index(self):
        self.payload.update(musicbrainz_id=B, is_monitored_lidarr=True)
        self.points[0]["id"] = vectors.point(B)
        self.assertEqual(self.call()["skipped"], 1)
        p = self.call(retire=True)
        self.assertTrue(p["rows"][0]["retiring"])
        self.call("apply", p, confirm=True)
        self.assertFalse(self.payload["in_lidarr"])
        self.assertFalse(self.payload["is_monitored_lidarr"])
        self.assertEqual(self.call(retire=True)["changes"], 0)

    def test_failed_checks_and_expiry_reject_changes(self):
        p = self.call()
        self.artist["monitored"] = False
        with self.assertRaisesRegex(ValueError, "Lidarr"):
            self.call("apply", p, confirm=True)
        p = self.call()
        self.payload["managed_by"] = "other"
        with self.assertRaisesRegex(ValueError, "Qdrant"):
            self.call("apply", p, confirm=True)
        with patch.object(time, "time", return_value=time.time() + 3700):
            self.assertEqual(self.call("status")["phase"], "idle")
        self.assertFalse(self.bodies)

    def test_bounded_multi_page_and_verified_batches(self):
        self.points = []
        for i in range(125):
            ident = f"{i:08d}-2222-3333-4444-555555555555"
            self.points.append(
                {"id": vectors.point(ident), "payload": dict(self.payload, musicbrainz_id=ident)}
            )
        p = self.call(retire=True)
        self.assertEqual(p["phase"], "scan")
        self.assertEqual(p["seen"], 64)
        self.assertEqual(self.call("status"), p)
        p = self.call("next", p)
        self.assertEqual(p["changes"], 125)
        self.assertEqual(len(self.call("status", page=7)["rows"]), 5)
        while p["phase"] != "done":
            old = p["written"]
            p = self.call("apply", p, confirm=True)
            self.assertLessEqual(p["written"] - old, 12)
        self.assertEqual(len(self.bodies), 125)
        self.assertFalse(self.call(retire=True)["changes"])

    def test_reset_and_guard_old_vector_writes(self):
        self.assertEqual(self.call("cancel", self.call())["phase"], "idle")
        base = "https://owner/collections/music"
        req = Mock(return_value={"version": "1.15.3"})
        with self.assertRaisesRegex(ValueError, "1.16"):
            vectors.guarded_upsert(self.ctx, base, {}, self.points, req)
        req = Mock(
            side_effect=[
                {"version": "1.16.0"},
                {"result": [dict(self.points[0], payload=dict(self.payload, managed_by="other"))]},
            ]
        )
        with self.assertRaisesRegex(ValueError, "Fremde"):
            vectors.guarded_upsert(self.ctx, base, {}, self.points, req)
        self.assertEqual(req.call_count, 2)

    def test_missing_era_retry_and_ambiguous_names(self):
        with patch.object(full, "lookup_era", return_value=None) as lookup:
            self.call(era=True)
            self.call(era=True)
            lookup.assert_called_once()
        del self.payload["managed_by"]
        self.payload["artist_name"] = "Other artist"
        p = self.call(legacy=True, era=True, retire=True)
        self.assertEqual(p["skipped"], 1)
        self.assertFalse(self.bodies)
