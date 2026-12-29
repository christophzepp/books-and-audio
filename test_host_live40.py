"""Offline checks for the optional, read-only host socket and playback monitor."""
import unittest
from unittest.mock import Mock, patch

import host_live40 as live
from test_host_profile40 import config


class Live(unittest.TestCase):
    def setUp(self):
        for name in ('subprocess.run', 'subprocess.Popen', 'socket.socket'):
            self.enterContext(patch(name, side_effect=AssertionError('unexpected host operation')))

    def test_only_status_is_accepted(self):
        current = Mock()
        current.snapshot.return_value = {'busy': []}
        bridge = live.ReadOnly({}, current)
        for msg in ({'op': 'execute'}, {'op': 'status', 'owner': 'override'},
                    {'op': 'result'}, {}, {'op': 'replacement'}):
            self.assertEqual(bridge.dispatch(msg), {})
        current.snapshot.assert_not_called()
        self.assertEqual(bridge.dispatch({'op': 'status'}), {'busy': []})
        current.snapshot.assert_called_once_with({})

    def test_resource_profile_forbids_an_execution_owner(self):
        approved = config()
        self.assertIs(live.profile(approved), approved)
        for change in (dict(owner='a'*64), dict(compare_only40=False),
                       dict(locks=[]), dict(replacement=True), dict(guards={})):
            with self.assertRaises(ValueError):
                live.profile(dict(approved, **change))

    def test_downloads_and_unreachable_players_are_distinct(self):
        players = {name: Mock() for name in live.PLAYBACK}
        for player in players.values():
            player.read_sessions.return_value = []
        monitor = live.Monitoring(players, {})
        with patch.object(live.host_activity40, 'download_state', return_value={}):
            monitor.update(100)
            self.assertEqual(monitor.sample['busy'], ['downloads'])
            self.assertFalse(monitor.sample['heavy_busy'])
            players['jellyfin'].read_sessions.side_effect = TimeoutError()
            monitor.update(101)
            self.assertTrue(monitor.sample['heavy_busy'])
            self.assertIn('jellyfin', monitor.sample['busy'])
            self.assertNotIn('audiobookshelf', monitor.sample['busy'])
            self.assertEqual(monitor.sample['drives'], {})

    def test_missing_drive_evidence_never_allows_an_active_drive(self):
        monitor = live.Monitoring({}, {}, {'/mnt/disk': 'test'})
        with patch.object(live.host_activity40, 'download_state', return_value={}), \
                patch.object(live.host_activity40, 'sectors', side_effect=OSError()):
            monitor.update(123)
        self.assertEqual(monitor.sample['drives'], {})
        self.assertTrue(monitor.sample['heavy_busy'])
