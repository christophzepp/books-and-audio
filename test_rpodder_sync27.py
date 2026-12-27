"""Exercise the applying worker with a private database and isolated transports."""
from contextlib import nullcontext
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

from admin_store import AdminStore
from pinepods_client import PinepodsClient, action_epoch
import podcast27 as control
from podcast_sync import fingerprint
from rpodder27 import _url_id
import rpodder_sync27 as sync


FEED = "https://publisher.test/feed"
URL = "https://publisher.test/episode.mp3"
PAIR = _url_id(FEED), _url_id(URL)
KEY = ":".join(PAIR)
DURATION = 1800


class Pine(PinepodsClient):
    """Keep actual PinePods planning and readback checks, replace wire I/O."""
    def __init__(self, version="0.9.2"):
        super().__init__("http://pinepods", "reader", "pine-fixture", api_key="fixture", server_version=version)
        self._native_user_id = 7
        self.row = dict(feed=FEED, episode=URL, title="Example", duration=DURATION, id=43)
        self.play(45)
        self.log = []
        self.lost = False
        self.receipt_delay = 0
        self.missing = False

    def play(self, position):
        self.row.update(position=position, completed=position == DURATION)

    def _native_episode(self, feed_url, enclosure_url, duration):
        if (feed_url, enclosure_url, duration) != (FEED, URL, DURATION):
            raise AssertionError("Wrong episode")
        return dict(episode_id=43, user_id=7, completed=self.row["completed"])

    def read_episode(self, feed, url, duration):
        native = self._native_episode(feed, url, duration)
        marker = next((item for item in reversed(self.log) if "_native_action" not in item), {})
        pos = self.row["position"]
        return dict(position=pos, native_position=None if self.missing else pos, missing=self.missing,
                    native_episode_id=native["episode_id"],
                    native_user_id=native["user_id"], native_completed=native["completed"],
                    status="finished" if native["completed"] else "in_progress" if pos else "not_started",
                    revision=(pos, native["completed"], len(self.log)), action=marker.get("action"),
                    updated_at=action_epoch(marker)+self.receipt_delay if marker else None, device=marker.get("device"),
                    gpodder_unique=bool(marker), native_duration=duration,
                    gpodder_raw_position=marker.get("position", 0), gpodder_raw_total=marker.get("total"),
                    gpodder_status=("finished" if marker.get("position") == duration else
                                    "in_progress" if marker.get("position") else "not_started"),
                    gpodder_position=marker.get("position", 0))

    def write_action(self, step):
        self.log.append(step)
        self.missing = False
        if "_native_action" in step:
            self.play(DURATION if step["_native_action"] == "completed" else 0)
            receipt = dict(accepted=True, native=True)
        else:
            position = step.get("position", 0)
            if self._rust_sync and step["action"] == "play":
                # Rust play alone never clears a prior completion.
                self.row.update(position=position, completed=self.row["completed"] or position == DURATION)
            else:
                self.play(position)
            stamp = action_epoch(step)
            receipt = (dict(accepted=True, timestamp=stamp, cursor=stamp-1) if self._rust_sync
                       else dict(accepted=True, timestamp=stamp+self.receipt_delay))
        if self.lost:
            raise TimeoutError("pine-fixture")
        return receipt


class Remote:
    """The receipt timestamp can lag playback, and adjacent polls overlap."""
    def __init__(self, clock, store):
        self.clock, self.store = clock, store
        self.stream, self.polls, self.posts, self.flights = [], [], [], []
        self.lost = False

    def append(self, position, *, total=DURATION, at=None, own=False):
        event = dict(feed=PAIR[0], episode=PAIR[1], action="new" if position is None else "play",
                     position=position, total=None if position is None else total, own=own,
                     timestamp=self.clock() if at is None else at)
        self.stream.append((self.clock(), event))
        return event

    def poll(self, since=None):
        self.polls.append(since)
        events = [row for at, row in self.stream if since is not None and at > since]
        return dict(devices=1, subscriptions=1, feeds=[PAIR[0]], initial=since is None,
                    timestamp=self.clock() - 60, actions=events)

    def current(self, feed, episode):
        if (feed, episode) != (FEED, URL):
            raise AssertionError("Wrong rPodder route")
        return max((row for _, row in self.stream), key=lambda row: row["timestamp"], default=None)

    def write(self, payload, *, expected):
        if self.current(payload["podcast"], payload["episode"]) != expected:
            raise AssertionError("Expected value was not the previous live reading")
        self.flights.append(control._read(self.store, "rpodder")["_uncertain"][KEY])
        self.posts.append(payload)
        result = self.append(payload.get("position"), at=payload["timestamp"], own=True)
        if self.lost:
            raise TimeoutError("remote-fixture")
        return result


class RPodderExchangeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        key = root / "key"
        key.write_bytes(Fernet.generate_key())
        self.store = AdminStore(root, key)
        self.pine = Pine()
        self.addCleanup(self.pine.close)
        # Keep plan timestamps in the past so tests never have to sleep.
        self.now = 1_700_000_000
        self.remote = Remote(lambda: self.now, self.store)
        self.bridge = SimpleNamespace(pinepods=self.pine, clock=lambda: self.now, config={
            "podcasts": {"pinepods_enabled": True, "abs_library_id": "podcasts"},
            "pinepods": {"url": "http://pinepods", "username": "reader"},
        })
        self.report = {"episodes": [dict(delivery_lookup=fingerprint([FEED, URL]),
                                         progress_status="unchanged", pine_status="enrolled")]}
        self.guard = self.start(patch.object(sync, "guard"))
        self.catalog = self.start(patch.object(sync, "catalog", side_effect=self.inventory))
        self.start(patch.object(sync, "RPodderClient", side_effect=lambda *_: nullcontext(self.remote)))
        self.start(patch.object(control, "time", SimpleNamespace(time=lambda: self.now)))
        control._save(self.store, "rpodder",
                      dict(enabled=True, bidirectional=True, interval=300, url="http://rpodder",
                           username="reader", secret="remote-fixture"))

    def start(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def inventory(self, pine, subscribed, wanted):
        self.assertIs(pine, self.pine)
        self.assertEqual(subscribed, {PAIR[0]})
        if self.pine.row["position"] or PAIR in wanted:
            return 1, {PAIR: dict(self.pine.row)}
        return 1, {}

    def cycle(self, *, advance=301, healthy=True):
        self.now += advance
        control.tick(self.store, self.bridge, self.report)
        state = control._read(self.store, "rpodder")
        self.assertIs(state["healthy"], healthy, state.get("error"))
        self.assertNotIn("fixture", str(control.public(state)))
        return state

    def test_baseline_drains_overlap_and_does_not_import_history(self):
        self.remote.append(DURATION, at=self.now - 7200)
        state = self.cycle(advance=0)
        self.assertEqual(self.remote.polls, [None, self.now-60])
        self.assertEqual(state["_baseline"][KEY][2:], [45, False])
        self.assertEqual(self.cycle()["stats"]["changes"], 0)
        self.assertEqual(self.pine.row["position"], 45)
        self.assertFalse(self.pine.log or self.remote.posts)
        self.guard.assert_not_called()

    def test_pinepods_to_rpodder_progress_completion_reset_and_own_echo(self):
        self.cycle()
        for i, position in enumerate((120, DURATION, 0), 1):
            self.pine.play(position)
            state = self.cycle()
            self.assertEqual(state["stats"]["sent"], i)
            self.assertEqual(self.remote.flights[-1]["direction"], "sent")
            self.assertEqual(self.remote.flights[-1]["goal"], [position, position == DURATION])
            self.assertFalse(state["_uncertain"])
            self.assertEqual(self.remote.posts[-1]["device"], "books-audio")
            self.assertEqual(self.remote.posts[-1]["action"], "play" if position else "new")
            self.assertEqual(self.remote.posts[-1].get("position", 0), position)
            self.assertEqual(self.cycle()["stats"]["changes"], 0)
            self.assertEqual(len(self.remote.posts), i)
        self.assertFalse(self.pine.log)
        self.assertEqual(self.guard.call_count, 3)

    def test_rpodder_to_rust_uses_posted_time_and_no_duplicate_native_actions(self):
        self.cycle()
        for n, position in enumerate((220, DURATION, None), 1):
            self.remote.append(position)
            state = self.cycle()
            self.assertEqual(state["stats"]["received"], n)
            self.assertEqual(self.pine.row["position"], position or 0)
            self.assertEqual(state["_baseline"][KEY][2:], [position or 0, position == DURATION])
            self.assertFalse(state["_incoming"] or state["_uncertain"])
            self.assertEqual(self.cycle()["stats"]["received"], n)
        self.assertEqual([step.get("_native_action", step["action"]) for step in self.pine.log],
                         ["play", "play", "new"])
        self.assertFalse(self.remote.posts)

    def test_rust_completed_to_partial_requires_separately_verified_new_then_play(self):
        self.pine.play(DURATION)
        self.cycle()
        self.remote.append(87)
        state = self.cycle()
        self.assertEqual([item["action"] for item in self.pine.log], ["new", "play"])
        self.assertEqual(action_epoch(self.pine.log[1]), action_epoch(self.pine.log[0])+1)
        self.assertEqual(state["_baseline"][KEY][2:], [87, False])
        self.assertEqual(state["stats"]["received"], 1)
        self.assertFalse(state["_uncertain"])

    def test_rust_partial_after_ambiguous_reset_is_never_sent(self):
        self.pine.play(DURATION)
        self.cycle()
        self.remote.append(87)
        self.pine.lost = True
        self.assertEqual(self.cycle()["stats"]["conflicts"], 1)
        self.pine.lost = False
        state = self.cycle()
        self.assertEqual([item["action"] for item in self.pine.log], ["new"])
        self.assertEqual(state["_uncertain"][KEY]["goal"], [87, False])
        self.assertEqual(state["stats"]["received"], 0)
        self.assertFalse(self.remote.posts)

    def test_legacy_validates_the_server_receipt_and_keeps_native_steps(self):
        self.pine = self.bridge.pinepods = Pine("0.9.0")
        self.addCleanup(self.pine.close)
        self.pine.receipt_delay = 2
        self.cycle()
        for n, position in enumerate((220, DURATION, None), 1):
            self.remote.append(position)
            state = self.cycle()
            self.assertEqual(state["stats"]["received"], n)
            self.assertFalse(state["_uncertain"])
        self.assertEqual([step.get("_native_action", step["action"]) for step in self.pine.log],
                         ["play", "play", "completed", "uncompleted", "new"])

    def test_legacy_other_receipt_at_same_position_remains_unconfirmed(self):
        self.pine = self.bridge.pinepods = Pine("0.9.0")
        self.addCleanup(self.pine.close)
        self.cycle()
        self.remote.append(290)
        original = self.pine.write_action
        def delayed(step):
            return dict(original(step), timestamp=action_epoch(step)+3)
        with patch.object(self.pine, "write_action", delayed):
            self.assertEqual(self.cycle()["stats"]["conflicts"], 1)
        state = self.cycle()
        self.assertTrue(state["_uncertain"])
        self.assertEqual(state["stats"]["received"], 0)
        self.assertEqual(len(self.pine.log), 1)

    def test_missing_history_or_fractional_position_never_sends_new(self):
        self.cycle()
        for pos, missing in ((0, True), (0.25, False)):
            self.pine.play(pos)
            self.pine.missing = missing
            state = self.cycle()
            self.assertEqual(state["stats"]["conflicts"], 1)
            self.assertEqual(state["_baseline"][KEY][2:], [45, False])
            self.assertFalse(state["_uncertain"] or self.remote.posts)

    def test_missing_history_does_not_prevent_verified_incoming_progress(self):
        self.pine.play(0)
        self.pine.missing = True
        self.cycle()
        self.remote.append(321)
        state = self.cycle()
        self.assertEqual(state["stats"]["received"], 1)
        self.assertEqual(self.pine.row["position"], 321)
        self.assertFalse(self.remote.posts)

    def test_unrepresentable_local_position_does_not_complete_a_remote_episode(self):
        self.cycle()
        self.pine.row.update(position=DURATION, completed=False)
        state = self.cycle()
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertFalse(state["_uncertain"] or self.remote.posts)

    def test_simultaneous_updates_remain_unresolved_and_redacted(self):
        self.cycle()
        self.pine.row["title"] = "URL https://private.test/?token=remote-fixture"
        self.pine.play(123)
        event = self.remote.append(321)
        for _ in range(2):
            state = self.cycle()
            self.assertEqual(state["stats"]["conflicts"], 1)
            self.assertEqual(state["_incoming"][KEY], event)
            self.assertEqual(state["_baseline"][KEY][2:], [45, False])
            self.assertEqual(state["differences"][0]["title"], "Podcastfolge")
        self.assertFalse(self.pine.log or self.remote.posts)

    def test_remote_change_after_initial_poll_stops_export_before_the_journal(self):
        self.cycle()
        self.pine.play(211)
        self.guard.side_effect = lambda _: self.remote.append(310)
        state = self.cycle()
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertFalse(state["_uncertain"] or self.pine.log or self.remote.posts)
        self.assertEqual(state["_baseline"][KEY][2:], [45, False])
        self.assertEqual(self.cycle()["stats"]["conflicts"], 1)

    def test_pine_change_after_poll_stops_import_before_the_journal(self):
        self.cycle()
        self.remote.append(211)
        self.guard.side_effect = lambda _: self.pine.play(310)
        state = self.cycle()
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertFalse(state["_uncertain"] or self.pine.log or self.remote.posts)
        self.assertEqual(state["_baseline"][KEY][2:], [45, False])
        self.assertEqual(self.cycle()["stats"]["conflicts"], 1)

    def test_rust_rejects_an_unrelated_receipt_even_if_the_position_matches(self):
        self.cycle()
        self.remote.append(200)
        self.pine.receipt_delay = 1
        state = self.cycle()
        self.assertTrue(state["_uncertain"])
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertEqual(self.cycle()["stats"]["received"], 0)
        self.assertEqual(len(self.pine.log), 1)

    def test_unrelated_same_device_echo_cannot_overwrite_a_different_position(self):
        self.cycle()
        self.remote.append(111, own=True)
        self.pine.play(222)
        state = self.cycle()
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertFalse(state["_uncertain"] or self.pine.log or self.remote.posts)

    def test_initial_read_keeps_completed_transfers_durable_until_batch_commit(self):
        self.cycle()
        new_url = "https://publisher.test/second.mp3"
        pair = PAIR[0], _url_id(new_url)
        self.pine.play(151)
        rows = {PAIR: dict(self.pine.row), pair: dict(self.pine.row, id=44, episode=new_url)}
        self.catalog.side_effect = lambda *_: (2, rows)
        self.remote.current = lambda *_: None
        observed = []
        def remember(_pine, _remote, _row, _direction, _goal, _snap, _event, now, _store, journal):
            journal(dict(timestamp=now, source="proof"))
            observed.append(control._read(self.store, "rpodder")["_uncertain"])
        with patch.object(sync, "_confirm", remember), patch.object(
                sync, "_snapshot", return_value={"position": 151, "native_completed": False}):
            state = self.cycle()
        self.assertEqual([len(x) for x in observed], [1, 2])
        self.assertEqual(set(observed[-1]), {KEY, ":".join(pair)})
        self.assertFalse(state["_uncertain"])
        self.assertEqual(state["stats"]["sent"], 2)

    def test_unrepresentable_remote_media_cannot_be_applied(self):
        self.cycle()
        for pos, total in ((0, DURATION), (17, DURATION+3), (DURATION-15, DURATION)):
            self.remote.append(pos, total=total)
            self.assertEqual(self.cycle()["stats"]["conflicts"], 1)
        self.assertFalse(self.pine.log or self.remote.posts)
        self.guard.assert_not_called()

    def test_local_episode_guard_and_read_only_mode_block_transfers(self):
        self.cycle()
        self.pine.play(456)
        for change in (dict(progress_status="blocked"), dict(pine_mode="status_only"),
                       dict(pine_status="waiting")):
            with patch.dict(self.report["episodes"][0], change):
                self.assertEqual(self.cycle()["stats"]["conflicts"], 1)
        state = control._read(self.store, "rpodder")
        control._save(self.store, "rpodder", dict(state, bidirectional=False))
        self.assertEqual(self.cycle()["stats"]["conflicts"], 1)
        self.assertFalse(self.pine.log or self.remote.posts)
        self.guard.assert_not_called()

    def test_pause_and_account_change_stop_the_remote_poll(self):
        old = self.cycle()
        polls = list(self.remote.polls)
        self.remote.append(123)
        self.store.pause(True)
        self.assertEqual(self.cycle(), old)
        self.store.pause(False)
        self.pine._native_user_id = 9
        self.assertEqual(self.cycle(healthy=False)["stats"], old["stats"])
        self.assertEqual(polls, self.remote.polls)
        self.assertFalse(self.pine.log or self.remote.posts)

    def test_failed_catalog_does_not_consume_new_receipts(self):
        old = self.cycle()
        self.remote.append(340)
        self.catalog.side_effect = TimeoutError("remote-fixture")
        failed = self.cycle(healthy=False)
        self.assertEqual(failed["stats"]["cursor"], old["stats"]["cursor"])
        self.assertEqual(failed["_seen"], old["_seen"])
        self.assertFalse(self.pine.log)
        self.catalog.side_effect = self.inventory
        self.assertEqual(self.cycle()["stats"]["received"], 1)
        self.assertEqual(self.pine.row["position"], 340)
        self.assertEqual(self.remote.polls[-2], self.remote.polls[-1])

    def test_uncertain_upload_after_lost_remote_response_only_reconciles(self):
        self.cycle()
        self.pine.play(222)
        self.remote.lost = True
        state = self.cycle()
        self.assertEqual(state["stats"]["sent"], 0)
        self.assertEqual(state["_uncertain"][KEY]["goal"], [222, False])
        self.assertEqual(len(self.remote.posts), 1)
        self.remote.lost = False
        self.assertFalse(self.cycle()["_uncertain"])
        self.assertEqual(self.cycle()["stats"]["sent"], 1)
        self.assertEqual(len(self.remote.posts), 1)
        self.assertFalse(self.pine.log)

    def test_unrelated_matching_remote_play_does_not_clear_a_lost_receipt(self):
        self.cycle()
        self.pine.play(222)
        self.remote.lost = True
        self.cycle()
        self.remote.lost = False
        self.remote.append(222, at=self.now+1)
        state = self.cycle()
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertEqual(state["stats"]["sent"], 0)
        self.assertEqual(state["_uncertain"][KEY]["goal"], [222, False])
        self.assertEqual(len(self.remote.posts), 1)

    def test_lost_pine_reply_reconciles_only_the_exact_client_event(self):
        self.cycle()
        self.remote.append(420)
        self.pine.lost = True
        state = self.cycle()
        self.assertNotIn(FEED, str(state["_uncertain"]))
        self.assertNotIn(URL, str(state["_uncertain"]))
        self.assertEqual(state["stats"]["received"], 0)
        self.pine.lost = False
        self.pine.log[0]["device"] = "pinepods"
        self.assertEqual(self.cycle()["stats"]["conflicts"], 1)
        self.pine.log[0]["device"] = self.pine.device_id
        state = self.cycle()
        self.assertEqual(state["stats"]["received"], 1)
        self.assertFalse(state["_uncertain"] or self.remote.posts)
        self.assertEqual(len(self.pine.log), 1)

    def test_lost_pine_reply_and_intervening_change_never_replay_old_goal(self):
        self.cycle()
        self.remote.append(420)
        self.pine.lost = True
        state = self.cycle()
        self.assertEqual(state["_uncertain"][KEY]["direction"], "received")
        self.assertEqual(self.pine.row["position"], 420)
        self.pine.lost = False
        self.pine.play(510)
        state = self.cycle()
        self.assertEqual(state["stats"]["conflicts"], 1)
        self.assertEqual(state["stats"]["received"], 0)
        self.assertEqual(state["_uncertain"][KEY]["goal"], [420, False])
        self.assertFalse(self.remote.posts)
        self.assertEqual(len(self.pine.log), 1)


if __name__ == "__main__":
    unittest.main()
