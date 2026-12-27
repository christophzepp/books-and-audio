"""Offline export of explicitly recorded matching calls. No network access."""

import json
import unittest

import ai22
import music22
import replay25
import test_ai22
import test_discovery25_rules


class Replay(unittest.TestCase):
    def setUp(self):
        self.rules = test_discovery25_rules.Rules()
        self.rules.setUp()
        self.addCleanup(self.rules.doCleanups)
        self.model = test_ai22.Policy()
        self.model.setUp()
        self.addCleanup(self.model.doCleanups)
        self.model.task(self.model.profile())
        self.rules.ctx["seal"] = self.model.ctx["seal"]
        self.rules.ctx["unseal"] = lambda value: (
            value[7:] if value.startswith("sealed:") else self.model.ctx["unseal"](value)
        )
        self.rules.ctx["ai_scoped"] = lambda task, question, svc: ai22.invoke(
            task, question, self.model.ctx, service=svc
        )

    def invoke(self):
        return self.rules.call("imports", service="radarr", ai=True)

    def export(self, mode="replay", **kwargs):
        state = self.rules.call("policy_get", service="radarr")
        return self.rules.call(
            "policy_" + mode, service="radarr", confirm=True, revision=state["revision"], **kwargs
        )

    def test_scoped_exact_response_and_outcome(self):
        self.rules.save(replay=True)
        self.invoke()
        self.assertEqual(self.model.model.call_count, 1)
        candidate = self.rules.call("accuracy_list")["rows"][0]
        self.rules.call(
            "accuracy_label", id=candidate["id"], revision=candidate["revision"], outcome="accepted"
        )
        result = self.export()
        self.assertEqual(len(result["rows"]), 1)
        row = dict(zip(result["columns"], result["rows"][0]))
        self.assertEqual(row["raw_reply"], test_ai22.VALID)
        self.assertEqual(row["resolution"], "accepted")
        self.assertEqual(row["prompt"], self.model.model.call_args.args[4])
        self.assertEqual(row["system"], self.model.model.call_args.args[3])
        self.assertNotIn(test_ai22.KEY, str(result))
        self.assertNotIn("raw_reply", str(self.export("records")))
        with music22.database(self.rules.ctx) as db:
            data = db.db.execute("SELECT payload FROM replay25").fetchone()[0]
            self.assertNotIn("reason", data)
        self.invoke()
        self.assertEqual(len(self.export()["rows"]), 1)
        self.rules.save(replay=False)
        with self.assertRaises(ValueError):
            self.export()
        self.rules.save(replay=True)
        self.assertFalse(self.export()["rows"])

    def test_no_reconstruction_from_cache(self):
        self.invoke()
        self.rules.save(replay=True)
        self.invoke()
        self.assertEqual(self.model.model.call_count, 1)
        self.assertFalse(self.export()["rows"])

    def test_capture_isolated_from_non_answers_credentials_tools_and_other_calls(self):
        with replay25.observe(True) as box:
            for body in [
                dict(reason=test_ai22.KEY),
                dict(reason="https://invalid"),
                dict(thinking="hidden"),
                dict(reason={"tool": "url"}),
            ]:
                replay25.capture("s", "{}", json.dumps(body), test_ai22.KEY, "test", "primary")
                self.assertFalse(box)
            replay25.capture("s", '{"diagnostics":[]}', test_ai22.VALID, "", "test", "primary")
            self.assertFalse(box)
            replay25.capture("s", "{}", test_ai22.VALID, "", "test", "second")
            self.assertFalse(box)
            replay25.capture("s", "{}", test_ai22.VALID, "", "test", "primary")
            self.assertEqual(box["raw_reply"], test_ai22.VALID)
        self.assertIsNone(replay25.active.get())

    def test_explicit_erasure(self):
        self.rules.save(replay=True)
        self.invoke()
        self.assertTrue(self.export()["rows"])
        self.export("erase")
        self.assertFalse(self.export()["rows"])
