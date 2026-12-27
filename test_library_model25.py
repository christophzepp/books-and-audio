"""Powarr test_llm08_policies cases with scoped provider grants and simulated Plex."""

import unittest
from unittest.mock import Mock

import test_ai22
import test_discovery25_library


class Policy(unittest.TestCase):
    def setUp(self):
        lib = self.lib = test_discovery25_library.Library()
        lib.setUp()
        self.addCleanup(lib.doCleanups)
        ai = self.ai = test_ai22.Policy()
        ai.setUp()
        self.addCleanup(ai.doCleanups)
        ai.ctx = lib.ctx
        self.primary = ai.profile("standard")
        self.extra = ai.profile("separate")
        self.task = "music.cleanup.sonarr"
        self.enable(True)
        self.lib.ctx["ai"] = Mock(side_effect=AssertionError("unexpected fallback"))
        ai.model.return_value = ('{"candidate_id":null,"confidence":0.95,"reason":"Hinweis"}', 5, 9)

    def enable(self, grant):
        grants = [self.primary] + ([self.extra] if grant else [])
        self.ai.task(self.primary, self.task, fallback=[self.extra], grants=grants)

    def profile(self, **args):
        return self.lib.invoke("pow_sections_profile", **(self.lib.args | args))

    def selection(self):
        return next(key for key, name in self.profile()["explain_models"].items() if "separate" in name)

    def test_scoped_model_and_revocation(self):
        route = self.selection()
        self.lib.save(explain_model=route)
        self.assertEqual(self.profile(section="7")["config"]["explain_model"], "")
        result = self.lib.invoke("pow_library", reasons=True, cleanup=True, **self.lib.args)["rows"][0]
        self.assertEqual(
            self.lib.invoke("pow_remove_explain", explain=result["explain"])["reason"], "Hinweis"
        )
        self.assertEqual(self.ai.model.call_args.args[2], "separate")
        self.ai.model.reset_mock()
        self.enable(False)
        self.assertNotIn(route, self.profile()["explain_models"])
        with self.assertRaises(ValueError):
            self.lib.invoke("pow_remove_advice", selection=result["selection"])
        with self.assertRaises(ValueError):
            self.lib.save(explain_model=route)
        self.ai.model.assert_not_called()

    def test_disabled_stale_and_conflicting_selection(self):
        before = self.lib.review()["rows"][0]["selection"]
        with self.assertRaises(ValueError):
            self.lib.save(explain_model="off", pending_advice=True)
        self.lib.save(explain_model="off")
        after = self.lib.invoke("pow_library", reasons=True, **self.lib.args)["rows"][0]
        self.assertNotIn("explain", after)
        with self.assertRaises(ValueError):
            self.lib.invoke("pow_remove_advice", selection=before)
        current = self.lib.review()["rows"][0]
        self.assertTrue(current["explain_disabled"])
        for second in (False, True):
            with self.assertRaises(ValueError):
                self.lib.invoke("pow_remove_advice", selection=current["selection"], second=second)
        self.ai.model.assert_not_called()
