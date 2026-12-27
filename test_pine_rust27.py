"""Verify Rust wire receipts against the native state and previous journals."""
import unittest
from unittest.mock import Mock

from pinepods_client import PinepodsClient, action_epoch
from test_pinepods_client import EPISODE, FEED, STAMP, PARALLEL, NEXTCLOUD


class RustReceipts(unittest.TestCase):
    def setUp(self):
        c = self.c = PinepodsClient('https://pine.example', 'reader', 'test', api_key='test', server_version='0.9.0')
        self.addCleanup(c.close)
        c._native_user_id = 9
        c._request = Mock(side_effect=[PARALLEL, {'target': NEXTCLOUD}])
        prior = c.identity_fingerprint
        self.assertEqual(c._verify_sync_mode(), 'both')
        self.assertEqual(c.identity_fingerprint, prior)
        self.native = dict(episode_id=7, user_id=9, duration=600, position=600, completed=True)
        c._native_episode = Mock(return_value=self.native)
        self.play = c.prepare_action(FEED, EPISODE, dict(status='finished', position=601.2), 601.2, STAMP)
        self.rows = [self.play]
        c.actions = Mock(return_value=dict(actions=self.rows))

    def read(self):
        return self.c.read_episode(FEED, EPISODE, 601.2)

    def test_returned_cursor_never_confirms_or_replaces_client_timestamp(self):
        c = self.c
        c.devices = Mock(return_value={c.device_id})
        t = action_epoch(STAMP)
        c._request = Mock(return_value={'timestamp': t+3, 'update_urls': []})
        self.assertEqual(c._write_gpodder(self.play), {'timestamp': t, 'cursor': t+3, 'accepted': True})
        old = dict(self.play, _server_timestamp=t+3)
        seen = self.read()
        self.assertTrue(c.action_confirmed(seen, old, 601.2))
        for change in (dict(updated_at=t+3), dict(device='other'), dict(native_completed=False),
                       dict(native_position=599), dict(gpodder_raw_total=601), dict(gpodder_raw_position=600)):
            self.assertFalse(c.action_confirmed(dict(seen, **change), old, 601.2))
        self.rows.append(dict(self.play, device='other'))
        self.assertFalse(c.action_confirmed(self.read(), old, 601.2))

    def test_confirm_native_echo_only_with_ordered_pair_from_expected_devices(self):
        c = self.c
        before = self.read()
        t = action_epoch(STAMP)
        native = dict(podcast=FEED, episode=EPISODE, action='play', timestamp=t+1, _user_id=9,
                      _episode_id=7, device=c.device_id, _native_action='completed')
        self.rows.append(dict(self.play, device='pinepods-internal-9', position=600, total=600, timestamp=t+2))
        seen = self.read()
        def verify(a=seen, p=before):
            return c.native_completion_echo(a, native, p, self.play)
        self.assertTrue(verify())
        self.assertFalse(verify(dict(seen, native_episode_id=8)))
        self.assertFalse(verify(dict(seen, device='pinepods-internal-10')))
        self.assertFalse(verify(p=dict(before, gpodder_revision='unknown')))
        self.rows.reverse()
        self.assertFalse(verify())
        self.rows.reverse()
        self.rows.insert(1, dict(self.play, timestamp=t+1, device='other'))
        self.assertFalse(verify())

    def test_plans_do_not_repost_completions_or_skip_reset_before_reopening(self):
        for target, position, order in (('finished',600,['play']), ('not_started',0,['new']),
                                        ('in_progress',150,['new','play'])):
            plan = self.c.prepare_actions(FEED, EPISODE, dict(status=target,position=position),600,STAMP)
            self.assertEqual([a['action'] for a in plan],order)
            self.assertTrue(all('_native_action' not in a for a in plan))
            self.assertEqual([action_epoch(a) for a in plan], [action_epoch(STAMP)+i for i in range(len(order))])

    def test_variant_reset_and_completion_require_correct_effects(self):
        c = self.c
        before = dict(own_duration=600,native_duration=600,native_episode_id=7,native_user_id=9,
                      native_completed=True,native_position=600,gpodder_status='finished')
        def plan(target):
            return c.prepare_status_actions(FEED, EPISODE, target, 600, STAMP, previous=before,
                                             expected_episode_id=7, expected_user_id=9)
        self.assertEqual([a['action'] for a in plan('in_progress')], ['new','play'])
        reset, = plan('not_started')
        c.read_variant_status = Mock(return_value=before)
        c._verify_sync_mode = Mock(return_value='both')
        c._write_gpodder = Mock()
        c.write_status_action(reset, expected=before)
        c._write_gpodder.assert_called_once()
        after = dict(before,native_completed=False,native_position=0,action='new',updated_at=action_epoch(STAMP),
                     device=c.device_id,gpodder_raw_position=0,gpodder_status='not_started')
        self.assertTrue(c.status_action_confirmed(after, reset, 600, previous=before))
        self.assertFalse(c.status_action_confirmed(dict(after,native_position=600), reset, 600, previous=before))
        before = after
        finish, = plan('finished')
        self.assertTrue(finish['_expected_native_completed'])
        saved = dict(before,native_completed=True,native_position=600,gpodder_status='finished',
                     gpodder_raw_total=600,gpodder_raw_position=600,action='play')
        finish['_server_timestamp'] = action_epoch(STAMP)+2
        self.assertTrue(c.status_action_confirmed(saved,finish,600,previous=before))
        self.assertFalse(c.status_action_confirmed(dict(saved,native_completed=False),finish,600,previous=before))
