"""Synthetic, read-only host responses. No backups, server or mail service required."""
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import Mock, patch

import ntfy_apps35 as apps
import ntfy_host35 as host
import ntfy_inputs35 as inputs
import retirement61


DAY = 86400
NOW = 1800000000
OLD = NOW - 21 * DAY
ROOT = "/private/stacks"
DOCS = "/private/document-apps/current"
EXTRA = ROOT + "/_backup_exports/fixture"
TEST = EXTRA + "-acceptance"
CONFIG = {ROOT: "Stacks", DOCS: "Docs", ROOT + "/_backup_exports/active": "Active"}


def snapshot(path, end=OLD, key="base", host="private-host", **changes):
    item = dict(source=dict(path=path, userName="private-user", host=host), id=key,
                endTime=datetime.fromtimestamp(end, timezone.utc).isoformat(),
                stats={}, rootEntry={"summ": {}})
    return {**item, **changes}


def inventory(rows, now=NOW, *, retired=(), sources=None, summary=()):
    sources = CONFIG if sources is None else sources
    content = [snapshot(path, NOW - 600) for path in sources] + list(rows)
    run = Mock(return_value=json.dumps(content))
    cfg = dict(protected_summary=True, discover_extra=True, sources=sources, summary_sources=list(summary))
    with patch.object(inputs, "kopia_meta", return_value=(set(retired), {}, {})):
        data = apps.host_snapshot("kopia", cfg, 0, now, run)
    run.assert_called_once_with(["docker", "exec", "kopia", "kopia", "snapshot", "list",
                                 "--all", "--json", "--incomplete", "--show-identical",
                                 "--manifest-id", "--no-retention"], 45)
    return data


def poll(data, old=None, **options):
    return apps.poll("kopia", options, old or {}, data)


class HistoricalBackups(unittest.TestCase):
    def test_migrate_legacy_observer_once_and_resume_on_opt_out(self):
        rows = [snapshot(f"{EXTRA}-{i}") for i in range(36)]
        rows += [snapshot(EXTRA + "-0", OLD - hours * 3600, str(hours)) for hours in (1, 2, 4, 15)]
        rows.append(snapshot(EXTRA + "-1", OLD - 33 * 60, "two"))
        data = inventory(rows)
        del data["test_exports"], data["monitored_extra"]
        approval = dict.fromkeys(data["extra_tokens"], OLD)
        before, _, _ = poll(data)
        self.assertEqual(len(before["issues"]), 36)
        before["review61"] = approval
        pending, _, _ = poll(dict(data, limited=True), before, kopia_retire=approval)
        self.assertEqual(pending["review61"], approval)
        self.assertFalse(pending["retired_backups"])
        self.assertFalse(poll(data, pending, kopia_retire=approval)[0]["retired_backups"])
        data["stamp"] = NOW + 1
        state, events, details = poll(data, pending, kopia_retire=approval)
        self.assertFalse(events)
        self.assertFalse(state["issues"])
        self.assertEqual(state["known"], sorted(CONFIG.values()))
        self.assertEqual(len(details["backups"]), 3)
        self.assertNotIn("review61", state)
        self.assertEqual(set(state["retired_backups"]), set(approval))
        self.assertEqual(len(details["retired_backups"]), 36)
        for item in details["retired_backups"]:
            self.assertEqual(item, dict(name=item["name"], last=OLD, at=NOW + 1, reason="Geprüfter Altbestand"))
        for token in ("private-", ROOT, DOCS, *[x[1] for x in data["extra_tokens"].values()]):
            self.assertNotIn(token, json.dumps(details))
        # Already verified sources stay out of an unrelated alarm or truncated event window.
        later = dict(data, limited=True, stamp=NOW + 3 * DAY, rows=data["rows"][:3], monitored_extra=[])
        stale, events, _ = poll(later, state)
        self.assertEqual(stale["retired_backups"], state["retired_backups"])
        self.assertEqual(stale["issues"], sorted(CONFIG.values()))
        self.assertEqual([e["kind"] for e in events], ["problem"] * 3)
        self.assertFalse(poll(later, stale)[1])
        restored, events, _ = poll(data, state, auto_cleanup=False)
        self.assertEqual(set(restored["issues"]), set(approval))
        self.assertFalse(restored["retired_backups"])
        self.assertEqual(restored["review61"], approval)
        self.assertTrue(all(e["kind"] == "problem" for e in events))

    def test_only_local_cursor_supplies_review_and_never_through_host_request(self):
        data = inventory([snapshot(EXTRA)])
        name, = data["extra_tokens"]
        response = Mock(return_value=dict(state="ready", key="kopia", stamp=NOW, data=data))
        forged = dict(kopia_retire={name: OLD})
        active, _, _ = host.poll(response, "kopia", forged, {})
        self.assertEqual(active["issues"], [name])
        evidence = {name: dict(last=OLD, tokens=active["extra_tokens"][name])}
        before = retirement61.reviewed("kopia", dict(active, since=NOW - 10), evidence, NOW)
        self.assertEqual(before["review61"], {name: OLD})
        with self.assertRaises(ValueError):
            retirement61.reviewed("kopia", active, evidence, NOW + 301)
        with self.assertRaises(ValueError):
            retirement61.reviewed("kopia", active, {name: dict(last=OLD, tokens=["a" * 64] * 2)}, NOW)
        pending = Mock(return_value=dict(state="pending", key="kopia"))
        self.assertEqual(host.poll(pending, "kopia", {}, before)[0], before)
        after, events, details = host.poll(response, "kopia", {}, before)
        response.assert_called_with({"op": "ntfy35", "key": "kopia", "since": NOW - 10})
        self.assertFalse(events)
        self.assertNotIn("review61", after)
        self.assertEqual(details["retired_backups"][0]["name"], name)
        disappeared = inventory([], now=NOW + 1)
        self.assertNotIn("review61", poll(disappeared, before)[0])

    def test_failure_beyond_event_window_and_legacy_unverified_window(self):
        base = snapshot(EXTRA)
        data = inventory([base])
        name, = data["extra_tokens"]
        approved = {name: OLD}
        before = poll(data, kopia_retire=approved)[0]
        busy = [snapshot(ROOT, NOW - i, str(i)) for i in range(1, 502)]
        hidden_failure = snapshot(EXTRA, OLD + 5, "bad", stats={"ignoredErrorCount": 1})
        later = inventory([base, hidden_failure, *busy], now=NOW + 1)
        self.assertTrue(later["limited"])
        self.assertNotIn(name, {row["source"] for row in later["rows"]})
        self.assertIn(name, later["monitored_extra"])
        self.assertIn(name, poll(later, before)[0]["issues"])
        clean = inventory([base, *busy], now=NOW + 1)
        self.assertNotIn(name, poll(clean, before)[0]["issues"])
        del clean["monitored_extra"]
        restored, _, _ = poll(clean, before)
        self.assertIn(name, restored["issues"])
        self.assertEqual(restored["review61"], approved)

    def test_only_one_off_trials_with_matching_production_source(self):
        date = datetime.fromtimestamp(OLD, timezone.utc).strftime("%Y%m%d")
        proof = "/private/document-apps/demo-{}-proof/current"
        trials = [TEST, TEST + "-" + "a" * 32, EXTRA + "-install-verification",
                  proof.format(date + "a"), f"/private/document-apps/demo-proof-{date}/current"]
        ordinary = [EXTRA, EXTRA + "-control", EXTRA + "-initial", EXTRA + "-test",
                    TEST + "-production", proof.format("20261399"), proof.format("20200101")]
        data = inventory([snapshot(path) for path in trials + ordinary] +
                         [snapshot(TEST, host="other"), snapshot(TEST + "-1-acceptance", NOW - DAY * 10)])
        self.assertNotIn("/private", json.dumps(data))
        state, notices, details = poll(data)
        self.assertEqual(len(state["retired_backups"]), len(trials))
        self.assertEqual(len(notices), len(ordinary) + 2)
        self.assertTrue(all(e["kind"] == "problem" for e in notices))
        self.assertEqual({e["reason"] for e in details["retired_backups"]}, {"Einmaliger Testexport"})
        self.assertFalse(poll(data, state)[1])

    def test_requires_protected_complete_inventory_and_current_primary(self):
        data = inventory([snapshot(TEST)])
        name, = data["extra_tokens"]
        for changes in (dict(configured=True), dict(limited=True), dict(expected=[]),
                        dict(extra_tokens={}), dict(extra_tokens={name: ["a", "b"]}),
                        dict(rows=data["rows"][:-1]), dict(rows=data["rows"][1:]),
                        dict(stamp=NOW + 3 * DAY)):
            with self.subTest(changes=list(changes)):
                self.assertIn(name, poll(dict(data, **changes), kopia_retire={name: OLD})[0]["issues"])
        del data["retired_tokens"]
        self.assertIn(name, poll(data)[0]["issues"])
        failed = inventory([snapshot(TEST), snapshot(ROOT, NOW - 60, "new", stats={"errorCount": 1})])
        self.assertIn(name, poll(failed)[0]["issues"])

    def test_review_is_exact_and_expires_on_change(self):
        data = inventory([snapshot(EXTRA)])
        name, = data["extra_tokens"]
        for approval in ({}, {name: OLD + 1}, {name: True}, {name: float(OLD)}, {"*": OLD}):
            self.assertIn(name, poll(data, kopia_retire=approval)[0]["issues"])
        approved = {name: OLD}
        before = dict(poll(data)[0], review61=approved)
        changed = inventory([snapshot(EXTRA, OLD + 1, "other")])
        active, _, _ = poll(changed, before, kopia_retire=approved)
        self.assertNotIn("review61", active)
        self.assertIn(name, active["issues"])
        self.assertIn(name, poll(data, active, kopia_retire=approved)[0]["issues"])
        # Neither an include filter nor an explicitly monitored host source may be overridden.
        self.assertIn(name, poll(data, include=[name], kopia_retire=approved)[0]["issues"])
        protected = inventory([snapshot(EXTRA)], summary=[EXTRA])
        self.assertIn(name, poll(protected, kopia_retire=approved)[0]["issues"])
        expected = inventory([], sources={**CONFIG, EXTRA: name})
        prev, _, _ = poll(expected)
        self.assertIn(name, poll(data, prev, kopia_retire=approved)[0]["issues"])

    def test_reject_recurring_or_failed_sources_even_with_approval(self):
        base = snapshot(TEST)
        cases = [[snapshot(TEST, OLD - DAY, "second")],
                 [snapshot(TEST, OLD - i, str(i)) for i in range(1, 6)]]
        for failure in (dict(incompleteReason="bad"), dict(incompleteReason="checkpoint"),
                        dict(stats={"ignoredErrorCount": 1}), dict(stats={"errorCount": 1}),
                        dict(rootEntry={"summ": {"numFailed": 1}})):
            cases.append([snapshot(TEST, OLD + 1, "failed", **failure)])
        for extra in cases:
            data = inventory([base, *extra])
            name, = data["extra_tokens"]
            state = poll(data, kopia_retire={name: OLD})[0]
            self.assertIn(name, state["issues"])
            self.assertNotIn(name, state["retired_backups"])
        repeated = inventory([base, snapshot(TEST, OLD - 60, "second")])
        active, _, _ = poll(repeated)
        self.assertIn(name, active["issues"])
        pruned = inventory([base], now=NOW + 1)
        self.assertIn(name, poll(pruned, active)[0]["issues"])

    def test_new_success_failure_or_identity_change_reactivate(self):
        base = snapshot(TEST)
        data = inventory([base])
        name, = data["extra_tokens"]
        archived, _, _ = poll(data)
        good = inventory([base, snapshot(TEST, NOW - 30, "new")])
        state, events, info = poll(good, archived)
        self.assertEqual([e["kind"] for e in events], ["success"])
        self.assertIn(name, info["available"])
        self.assertFalse(state["retired_backups"])
        self.assertIn(name, poll(dict(good, stamp=NOW + 3 * DAY), state)[0]["issues"])
        bad = inventory([base, snapshot(TEST, NOW - 30, "bad", stats={"errorCount": 1})])
        state, notices, _ = poll(bad, archived)
        self.assertTrue(notices)
        self.assertTrue(all(e["kind"] == "problem" for e in notices))
        self.assertIn(name, state["issues"])
        self.assertIn(name, poll(data, state)[0]["issues"])
        changed = dict(data, extra_tokens={name: ["b" * 64, "c" * 64]})
        self.assertIn(name, poll(changed, archived)[0]["issues"])
        missing, notices, _ = poll(inventory([]), archived)
        self.assertFalse(notices)
        self.assertEqual(missing["retired_backups"], archived["retired_backups"])
        retired = inventory([], retired=[inputs.digest(TEST)])
        done, notices, _ = poll(retired, missing)
        self.assertFalse(done["retired_backups"])
        self.assertFalse(notices)


if __name__ == "__main__":
    unittest.main()
