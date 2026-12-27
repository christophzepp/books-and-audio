import unittest
from unittest.mock import patch

import discovery25_followup as follow
import music_care as care
import test_discovery24 as original


class TestFollowUp(unittest.TestCase):
    def setUp(self):
        c = self.c = original.Disposal()
        self.addCleanup(c.doCleanups)
        c.setUp()
        entry = c.plan()
        decision = c.act("check", **entry)
        result = c.act(
            "execute",
            id=entry["id"],
            revision=decision["revision"],
            key=decision["key"],
            confirm=True,
            phrase="DATEI LÖSCHEN",
        )
        c.movie.update(movieFileId=0, hasFile=False)
        old = care.api.side_effect
        care.api.side_effect = lambda cfg, app, path, params=None: (
            {"appName": "Radarr"} if path.endswith("/system/status") else old(cfg, app, path, params)
        )
        self.args = {"receipt": result["history"][0]["receipt"], "command": "drop"}

    def test_followup_bound_and_empty(self):
        c = self.c
        plan = c.act("follow_preview", **self.args)
        final = dict(self.args, key=plan["key"], phrase=plan["phrase"], confirm=True)
        with patch.object(follow, "request", side_effect=[204, 404]) as req:
            with self.assertRaises(ValueError):
                c.act("follow_confirm", **dict(final, phrase=""))
            c.movie["hasFile"] = True
            with self.assertRaises(ValueError):
                c.act("follow_confirm", **final)
            c.movie["hasFile"] = False
            req.assert_not_called()
            self.assertEqual(
                c.act("follow_confirm", **final)["history"][0]["next"], "Leerer Eintrag entfernt"
            )
            self.assertEqual(req.call_args_list[0].args[1]["deleteFiles"], "false")
            with self.assertRaises(ValueError):
                c.act("follow_confirm", **final)

    def test_recheck_requests_and_identity(self):
        c = self.c
        c.requests.append({"media": {"mediaType": "movie", "tmdbId": 45}})
        with self.assertRaises(ValueError):
            c.act("follow_preview", **self.args)
        c.requests.clear()
        c.movie["path"] = "/films/other"
        with self.assertRaises(ValueError):
            c.act("follow_preview", **self.args)
        self.assertTrue(follow.requested({"Guid": [{"id": "tvdb://3"}]}, "Series", {("tv", "tvdbId", 3)}))

    def test_stop_overwrites_only_monitored(self):
        c = self.c
        c.movie["monitored"] = True
        self.args["command"] = "stop"
        plan = c.act("follow_preview", **self.args)
        with patch.object(follow, "request", side_effect=[{}, dict(c.movie, monitored=False)]) as req:
            res = c.act("follow_confirm", **self.args, key=plan["key"], phrase=plan["phrase"], confirm=True)
            self.assertEqual(res["history"][0]["next"], "Überwachung beendet")
            self.assertEqual(req.call_args_list[0].kwargs["data"], dict(c.movie, monitored=False))
