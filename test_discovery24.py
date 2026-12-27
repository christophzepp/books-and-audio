"""Offline checks with the normal Books & Audio dispatcher. No real API keys, files or services."""

import time
from unittest.mock import Mock, patch

import discovery23_powarr as pow
import discovery24 as studio
import discovery24_cleanup as disposal
import discovery24_listening as history
import music22
import music_care as care
import music_discovery
import test_discovery23_playlists as playlists
from test_discovery23 import A, B
from test_discovery23_native import Case


class Personal(Case):
    def setUp(self):
        super().setUp()
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, recommendations=True))
        for name, scope in [("lastfm", ""), ("listenbrainz", ""), ("plex", "7"), ("tautulli", "42")]:
            music22.handle(
                "discovery_save",
                {"source": name, "url": "https://" + name, "key": name + "-token", "scope": scope},
                self.ctx,
            )

    def act(self, action, **kw):
        if action != "state" and "revision" not in kw:
            kw["revision"] = self.act("state")["revision"]
        return self.invoke("studio_" + action, **kw)

    def test_account_priority_replays_and_preview(self):
        self.act(
            "save",
            config={
                "order": "lastfm,listenbrainz,plex,tautulli",
                "plex": "42",
                "tautulli": "42",
                "lastfm": "me",
                "listenbrainz": "me",
            },
        )
        now = int(time.time()) - 600

        def read(url, args, headers):
            if "listenbrainz" in url:
                return {
                    "payload": {
                        "listens": [
                            {
                                "listened_at": now,
                                "track_metadata": {"artist_name": "Seed", "track_name": "Hit (Remastered)"},
                            }
                        ]
                    }
                }
            if "/2.0/" in url:
                return {
                    "recenttracks": {
                        "track": [
                            {"artist": {"#text": "Seed", "mbid": A}, "name": "Hit", "date": {"uts": now + x}}
                            for x in (2, 180)
                        ]
                    }
                }
            if "plex" in url:
                row = {
                    "type": "track",
                    "viewedAt": now,
                    "accountID": 42,
                    "librarySectionID": 7,
                    "title": "Hit",
                    "grandparentTitle": "Seed",
                }
                return {
                    "MediaContainer": {
                        "Metadata": [row, dict(row, accountID=999, grandparentTitle="Private")]
                    }
                }
            self.assertEqual(args["user_id"], "42")
            return {
                "response": {
                    "data": {
                        "data": [
                            {
                                "media_type": "track",
                                "user_id": 42,
                                "started": now,
                                "grandparent_title": "Seed",
                                "title": "Hit",
                                "play_duration": 40,
                            }
                        ]
                    }
                }
            }

        calls = self.swap(history, "request", side_effect=read)
        simulated = self.act("preview")
        self.assertNotIn("Private", str(simulated))
        self.assertEqual(simulated["duplicates"], 3)
        self.assertEqual(simulated["plays"], 2)
        self.assertEqual(simulated["examples"][0]["primary"], "lastfm")
        self.assertEqual(self.act("report")["plays"], 0)
        self.assertEqual(self.act("sync")["artists"][0]["mbid"], A)
        self.assertEqual(self.act("backfill")["added"], 0)
        self.assertEqual(self.act("report")["plays"], 2)
        self.assertEqual(calls.call_count, 12)
        music22.handle("discovery_save", {"source": "lastfm", "key": "other-token"}, self.ctx)
        self.assertTrue(self.act("state")["changed"])
        with self.assertRaises(ValueError):
            self.act("report")

    def test_radio_scheduler_consent_scope_and_batch(self):
        cfg = {
            "scheduled": True,
            "seeds": "Seed",
            "labs": True,
            "sources": 2,
            "genres": "soul",
            "quality": 2,
            "metadata": 3,
            "require_mbid": True,
        }
        with self.assertRaises(ValueError):
            self.act("save", config=cfg)
        self.act("save", config=cfg, consent=True)

        def lastfm(url, args, headers):
            if args["method"] == "artist.getInfo":
                return {
                    "artist": {
                        "mbid": A if args["artist"] == "Seed" else B,
                        "tags": {"tag": [{"name": "Soul"}]},
                        "stats": {"listeners": "200"},
                    }
                }
            return {"similarartists": {"artist": [{"name": "Tip", "match": ".85", "mbid": B}]}}

        remote = self.swap(pow, "request", side_effect=lastfm)
        labs = self.swap(
            studio, "request", return_value={"data": [{"name": "Tip", "artist_mbid": B, "score": 4}]}
        )
        self.ctx["media_allowed"] = lambda: False
        self.assertFalse(self.tick())
        remote.assert_not_called()
        self.ctx["media_allowed"] = lambda: True
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        result = self.act("state")
        self.assertTrue(result["archive"], result["note"])
        first = result["archive"][0]
        self.assertEqual(first["rows"][0]["sources"], ["Last.fm", "ListenBrainz"])
        self.assertEqual(labs.call_args.args[1]["artist_mbids"], A)
        self.assertFalse(self.api.commands)
        chosen = {"ids": [first["rows"][0]["id"]], "batch": first["batch"]}
        original = self.api.get

        def get(route, **kw):
            return {
                "artist/lookup": [{"artistName": "Tip", "foreignArtistId": B}],
                "rootfolder": [{"path": "/data/music"}],
                "qualityprofile": [{"id": 2}],
                "metadataprofile": [{"id": 3}],
            }.get(route, original(route, **kw))

        self.api.get = get
        self.api.call = Mock(return_value={"id": 7, "foreignArtistId": B, "monitored": False})
        plan = self.act("preview_add", **chosen)
        with self.assertRaises(ValueError):
            self.act("add", **chosen, key=plan["key"])
        self.api.call.assert_not_called()
        self.assertEqual(self.act("add", **chosen, key=plan["key"], confirm=True)["added"], 1)
        self.assertFalse(self.api.call.call_args.kwargs["data"]["monitored"])
        with self.assertRaises(ValueError):
            self.act("add", **chosen, key=plan["key"], confirm=True)
        self.api.call.assert_called_once()
        self.assertEqual(self.act("stats"), {"proposed": 1, "added": 1, "pending": 0})
        batch = {"batch": first["batch"], "at": first["at"]}
        self.assertEqual(
            self.act("curate", mode="simulate", config={"exclude": "Tip"}, **batch)["artists"], []
        )
        with self.assertRaises(ValueError):
            self.act("curate", mode="mbid", **batch)
        self.act("curate", mode="refresh", consent=True, confirm=True, **batch)
        self.assertEqual(len(self.act("state")["archive"]), 2)
        r = self.act("curate", mode="mbid", confirm=True, **batch)
        self.assertNotEqual(r["archive"][1]["batch"], batch["batch"])
        self.api.call.assert_called_once()

    def test_vectors_bound_to_collection(self):
        music22.handle(
            "discovery_save",
            {"source": "qdrant", "url": "https://qd", "key": "private", "scope": "music"},
            self.ctx,
        )
        self.act("save", config={"ollama": "https://ollama", "model": "test"})
        stored = []

        def read(url, args, headers, data=None, method=None):
            if "ollama" in url:
                self.assertEqual(headers, {})
                return {"embeddings": [[0.1, 0.2]]}
            self.assertEqual(headers["api-key"], "private")
            if url=="https://qd/":
                return {"version":"1.16.0"}
            if url.endswith("/points") and method is None:
                return {"result":list(stored)}
            if method == "PUT":
                self.assertEqual(data["update_mode"],"insert_only")
                stored.extend(data["points"])
                self.assertEqual(data["points"][0]["payload"]["musicbrainz_id"], A)
                return {"result": {"status": "completed"}}
            return {"result": {"config": {"params": {"vectors": {"size": 2}}}}}

        calls = self.swap(studio, "request", side_effect=read)
        with self.assertRaises(ValueError):
            self.act("vectors")
        self.assertEqual(self.act("vectors", confirm=True), {"count": 1, "total": 1})
        self.assertEqual(self.act("vectors", confirm=True), {"count": 1, "total": 1})
        self.assertEqual(calls.call_count, 6)
        self.assertEqual(self.act("vectors", confirm=True,restart=True), {"count": 1, "total": 1})
        self.assertEqual(calls.call_count,7)
        self.assertTrue(calls.call_args.args[0].endswith('/points'))


class Audit(Case):
    def setUp(self):
        super().setUp()
        care.configure(self.ctx, {"service": "lidarr", "url": "http://lidarr", "key": "example"})
        self.row = {"title": "Artist - Album", "downloadId": "123", "trackedDownloadState": "importFailed"}

        def read(cfg, service, path, params):
            return {
                "queue": {"records": [self.row]},
                "history": {"records": [{"downloadId": "123", "albumId": 42}]},
                "album": [{"id": 42, "artistName": "Artist", "title": "Album"}],
            }[path.split("/")[-1]]

        self.remote = self.swap(care, "api", side_effect=read)
        self.ctx["ai"] = Mock(
            return_value={"ok": True, "reason": "Ok", "candidate_id": "first", "confidence": 0.98}
        )

    def test_queue_requires_complete_snapshot_before_orphaned_status(self):
        def step(action, **p):
            return self.invoke("pow_" + action, service="lidarr", **p)

        step("imports")
        pending = step("queue_list")
        key = pending["rows"][0]["id"]
        rejected = step(
            "queue_mark", revision=pending["revision"], ids=[key], target="rejected", confirm=True
        )
        self.assertEqual(rejected["summary"]["failed"], 1)
        with self.assertRaises(ValueError):
            step("queue_mark", revision=pending["revision"], ids=[key], target="suggested", confirm=True)
        step("queue_mark", revision=rejected["revision"], ids=[key], target="suggested", confirm=True)
        self.remote.side_effect = None
        self.remote.return_value = {"records": [], "totalRecords": 135}
        step("imports")
        self.assertEqual(step("queue_list")["summary"]["suggested"], 1)
        self.remote.return_value = {"records": [], "totalRecords": 0}
        step("imports")
        self.assertEqual(step("queue_list")["rows"][0]["status"], "orphan_pending")
        with patch("discovery24_queue.time.time", return_value=time.time() + 620):
            step("imports")
        lost = step("queue_list")
        self.assertEqual(lost["summary"]["closed_external"], 1)
        held = step("queue_mark", revision=lost["revision"], ids=[key], target="keep", confirm=True)
        step("imports")
        self.assertEqual(step("queue_list")["rows"][0]["status"], "keep")
        final = step("queue_mark", revision=held["revision"], ids=[key], target="orphaned", confirm=True)
        self.assertEqual(final["summary"]["orphaned"], 1)
        self.assertEqual(final["summary"]["verified"], 0)

    def test_failed_opinions_pause_independently_and_can_be_reset(self):
        self.ctx["ai"].return_value = {"ok": False}
        for _ in range(2):
            self.invoke("pow_imports", service="lidarr", errors=1, ai=True)
        self.ctx["ai"].assert_called_once()
        s = self.invoke("pow_audit_state")
        self.assertEqual(len(s["gates"]), 1)
        self.assertEqual(s["gates"][0]["task"], "music.match")
        self.ctx["ai"].return_value = {
            "ok": True,
            "reason": "Ok",
            "candidate_id": "first",
            "confidence": 0.98,
        }
        second = self.invoke("pow_imports", service="lidarr", errors=1, second=True)
        self.assertTrue(second["rows"][0]["strong"])
        self.invoke(
            "pow_audit_reset", service="lidarr", task="music.match", revision=s["revision"], confirm=True
        )
        self.assertTrue(self.invoke("pow_imports", service="lidarr", errors=1, ai=True)["rows"][0]["strong"])
        self.assertEqual(self.invoke("pow_audit_state")["gates"], [])

    def test_independent_assessment_disagreement_mismatch(self):
        r = self.invoke("pow_imports", service="lidarr", second=True)["rows"][0]
        self.assertEqual(self.ctx["ai"].call_args.args[0], "music.second")
        self.assertTrue(r["strong"])
        self.assertNotIn("assessment", r)
        self.assertIn("assessment", r["second"])
        self.ctx["ai"].side_effect = [
            {"ok": True, "reason": "Ok", "candidate_id": "first", "confidence": 0.98},
            {"ok": True, "reason": "No", "candidate_id": "mismatch", "confidence": 0.98},
        ]
        r = self.invoke("pow_imports", service="lidarr", second=True, ai=True)["rows"][0]
        self.assertFalse(r["strong"])
        self.assertEqual(r["cause"], "llm_disagrees")

    def test_audit_schedule_stops_suspicious_before_model(self):
        self.row.update(files=[{"relativePath": "album/Cover.exe"}])
        s = self.invoke("pow_audit_state")
        self.invoke("pow_audit_save", service="lidarr", ai=True, confirm=True, revision=s["revision"])
        self.assertTrue(self.tick())
        self.ctx["ai"].assert_not_called()
        r = self.invoke("pow_audit_last", service="lidarr")["rows"][0]
        self.assertFalse(r["strong"])
        self.assertTrue(r["suspicious"])
        self.assertEqual(self.invoke("pow_audit_state")["log"][0]["evaluated"], 1)
        self.assertFalse(self.tick())


class Disposal(Case):
    def setUp(self):
        super().setUp()
        for service in ("jellyfin", "radarr", "seerr", "bazarr"):
            care.configure(
                self.ctx, {"service": service, "url": "http://" + service, "key": "test", "scope": "a" * 32}
            )
        self.source = {
            "Id": "1",
            "Name": "Film",
            "UserData": {"PlayCount": 3},
            "MediaSources": [{"Size": 128, "Path": "/films/Film/Film.mkv"}],
        }
        self.movie = {"id": 2, "path": "/films/Film", "monitored": False, "tmdbId": 45, "movieFileId": 30}
        self.file = {
            "id": 30,
            "path": "/films/Film/Film.mkv",
            "movieId": 2,
            "size": 128,
            "dateAdded": "2020-01-02",
        }
        self.requests = []

        def read(cfg, service, path, params=None):
            return {
                "/Items": {"Items": [self.source]},
                "/Sessions": [],
                "/api/v3/moviefile/30": self.file,
                "/api/v3/movie/2": self.movie,
                "/api/v3/queue": {"totalRecords": 0},
                "/api/movies": {"data": [{"subtitles": ["de"], "missing_subtitles": ["en"]}]},
                "/api/v1/request": {"results": self.requests, "pageInfo": {"results": len(self.requests)}},
            }[path]

        self.swap(care, "api", side_effect=read)
        self.remote = self.swap(disposal, "request", side_effect=[204, 404])
        rows = self.invoke("pow_library", service="jellyfin", kind="Movie", cleanup=True)["rows"]
        self.args = {"selection": rows[0]["selection"], "file": 30}

    def act(self, action, **kwargs):
        return self.invoke("pow_remove_" + action, **kwargs)

    def plan(self, days=0):
        s = self.act("state")
        self.act("grant", revision=s["revision"], confirm=True, enabled=True, days=days)
        pr = self.act("preview", **self.args)
        self.assertEqual(pr["subtitles"], 2)
        planned = self.act("plan", **self.args, key=pr["key"], confirm=True)
        return {"id": planned["rows"][0]["id"], "revision": planned["revision"]}

    def test_restore_cancels_previously_authorized_deletion(self):
        args=self.plan()
        decision=self.act("check",**args)
        with self.assertRaises(ValueError):
            self.act("restore",ids=[args["id"]],revision=args["revision"],confirm=True)
        recovered=self.act("restore",ids=[args["id"]],revision=decision["revision"],confirm=True)
        self.assertEqual(recovered["rows"],[])
        with self.assertRaises(ValueError):
            self.act("execute",id=args["id"],revision=decision["revision"],key=decision["key"],confirm=True,phrase="DATEI LÖSCHEN")
        self.remote.assert_not_called()

    def test_extra_grant_and_typed_freshness_required(self):
        pr = self.act("preview", **self.args)
        with self.assertRaises(ValueError):
            self.act("plan", **self.args, key=pr["key"], confirm=True)
        entry = self.plan()
        with self.assertRaises(ValueError):
            self.act("execute", **entry, confirm=True, phrase="DATEI LÖSCHEN")
        decision = self.act("check", **entry)
        final = {"id": entry["id"], "revision": decision["revision"], "key": decision["key"], "confirm": True}
        with self.assertRaises(ValueError):
            self.act("execute", **final, phrase="not confirmed")
        self.remote.assert_not_called()
        report = self.act("execute", **final, phrase="DATEI LÖSCHEN")
        self.assertEqual(report["bytes"], 128)
        self.assertFalse(report["rows"])
        self.assertEqual(self.remote.call_args_list[0].args[0], "http://radarr/api/v3/moviefile/30")
        self.assertEqual(self.remote.call_args_list[0].kwargs["method"], "DELETE")
        with self.assertRaises(ValueError):
            self.act("execute", **final, phrase="DATEI LÖSCHEN")
        self.assertEqual(self.remote.call_count, 2)

    def test_deferred_cancelled_and_protected(self):
        args = self.plan(days=3)
        with self.assertRaises(ValueError):
            self.act("check", **args)
        self.assertEqual(self.act("cancel", **args)["rows"], [])
        self.movie["monitored"] = True
        with self.assertRaises(ValueError):
            self.act("preview", **self.args)
        self.movie["monitored"] = False
        self.requests.append({"media": {"mediaType": "movie", "tmdbId": 45}})
        with self.assertRaises(ValueError):
            self.act("preview", **self.args)
        self.remote.assert_not_called()

    def test_changed_media_after_confirmation(self):
        args = self.plan()
        decision = self.act("check", **args)
        self.source["UserData"]["PlaybackPositionTicks"] = 100
        with self.assertRaises(ValueError):
            self.act(
                "execute",
                id=args["id"],
                revision=decision["revision"],
                key=decision["key"],
                confirm=True,
                phrase="DATEI LÖSCHEN",
            )
        self.remote.assert_not_called()


class PlaylistReview(Case):
    def test_local_rejection_and_history(self):
        item = playlists.Playlists()
        self.addCleanup(item.doCleanups)
        item.setUp()
        key = item.save()
        batch = item.open(key)
        keep = [x["id"] for x in batch["rows"][1:]]
        state = item.mix("select", id=key, keep=keep, confirm=True, remember=True)
        self.assertEqual(state["rows"][0]["count"], len(keep))
        with self.assertRaises(ValueError):
            item.music("plex_preview", batch=batch["batch"], ids=keep, title="Test")
        new = item.open(key)
        self.assertNotIn(batch["rows"][0]["ref"], [x["ref"] for x in new["rows"]])
        self.assertEqual(len(item.mix("review", id=key)["history"]), 2)
        self.assertFalse(item.posts)


class ManagedPlaylist(Case):
    def setUp(self):
        super().setUp()
        import discovery24_plex

        self.item = playlists.Playlists()
        self.addCleanup(self.item.doCleanups)
        self.item.setUp()
        self.key = self.item.save(scheduled=True)
        self.item.open(self.key)
        self.swap(music_discovery, "request", side_effect=self.item.read)
        self.swap(discovery24_plex, "request", side_effect=self.plex)
        self.actions = []
        self.tracks = {}
        self.fail = False

    def plex(self, url, args, headers, method=None, status_only=False):
        self.assertIn("X-Plex-Token", headers)
        if method:
            self.actions.append((method, url))
        if self.fail:
            raise TimeoutError("example")
        if method in ("PUT", "POST"):
            for k in args["uri"].split("/")[-1].split(","):
                self.tracks[k] = int(k) * 3
            if method == "POST":
                self.item.playlists = [{"title": "Workout", "ratingKey": 100, "playlistType": "audio"}]
                return {"MediaContainer": {"Metadata": self.item.playlists}}
            return 200
        if method == "DELETE":
            if "/items/" in url:
                membership = int(url.split("/")[-1])
                del self.tracks[next(k for k, v in self.tracks.items() if v == membership)]
            return 204
        return {
            "MediaContainer": {
                "Metadata": [
                    {"type": "track", "ratingKey": k, "playlistItemID": v} for k, v in self.tracks.items()
                ]
            }
        }

    def enable(self, mode):
        args = {"id": self.key, "mode": mode}
        preview = self.item.mix("manage_preview", **args)
        with self.assertRaises(ValueError):
            self.item.mix("manage_enable", **args, key=preview["key"])
        return self.item.mix("manage_enable", **args, key=preview["key"], confirm=True)

    def test_create_append_prune_and_confirmed_removal(self):
        self.enable("append")
        self.assertEqual(len(self.tracks), 3)
        self.item.sonic = False
        self.item.mix("generate", id=self.key)
        self.enable("append")
        self.assertEqual(len(self.tracks), 5)
        self.enable("refresh")
        self.assertEqual(len(self.tracks), 3)
        self.assertEqual(sorted(self.tracks), ["11", "21", "31"])
        self.assertEqual(
            {url for method, url in self.actions if method == "DELETE"},
            {"http://plex/playlists/100/items/36", "http://plex/playlists/100/items/66"},
        )
        check = self.item.mix("manage_unlink_preview", id=self.key)
        result = self.item.mix("manage_unlink", id=self.key, confirm=True, key=check["key"])
        self.assertFalse(result["rows"][0]["linked"])
        self.assertEqual(self.actions[-1], ("DELETE", "http://plex/playlists/100"))

    def test_foreign_members_unchanged(self):
        self.enable("refresh")
        self.tracks["999"] = 112
        with self.assertRaises(ValueError):
            self.item.mix("manage_unlink_preview", id=self.key)
        self.assertEqual(len(self.actions), 1)

    def test_timeout_does_not_repeat(self):
        self.fail = True
        with self.assertRaises(ValueError):
            self.enable("append")
        self.fail = False
        with self.assertRaises(ValueError):
            self.enable("append")
        self.assertEqual(len(self.actions), 1)
