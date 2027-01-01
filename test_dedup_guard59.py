"""Offline checks for the standalone guard module."""
import unittest
from unittest.mock import Mock, patch

from host_plan40 import dedup_guard59 as dedup_guard


class GuardTests(unittest.TestCase):
    def test_reserved_names(self):
        for name in ('example', 'ExAMPLE.1', 'Example.01.2'):
            self.assertTrue(dedup_guard.protected_category(name, {'example'}))
        for name in ('other', 'example2', 'example.text.2'):
            self.assertFalse(dedup_guard.protected_category(name, {'example'}))

    @patch.object(dedup_guard, 'time')
    def test_one_transient(self, clock):
        clock.monotonic.return_value = 0
        read = Mock(side_effect=[RuntimeError('clients_unavailable'), 'ready'])
        stats = {}
        result = dedup_guard.initial_snapshot(read, RuntimeError, 360, stats)
        self.assertEqual(result, 'ready')
        self.assertEqual(read.call_count, 2)
        clock.sleep.assert_called_once_with(5)
        self.assertEqual(stats, {'client_retries': 1})

    @patch.object(dedup_guard, 'time')
    def test_failed_or_late_probe(self, clock):
        clock.monotonic.return_value = 0
        for reason, deadline in (('clients_unavailable', 119), ('clients_timeout', 360),
                                 ('history_incomplete', 360)):
            read = Mock(side_effect=RuntimeError(reason))
            with self.assertRaisesRegex(RuntimeError, reason):
                dedup_guard.initial_snapshot(read, RuntimeError, deadline, {})
            read.assert_called_once()
        clock.sleep.assert_not_called()

    @patch.object(dedup_guard, 'time')
    def test_late_wakeup_ends_retries(self, clock):
        clock.monotonic.side_effect = [0, 0, 90]
        read = Mock(side_effect=RuntimeError('clients_unavailable'))
        with self.assertRaisesRegex(RuntimeError, 'clients_unavailable'):
            dedup_guard.initial_snapshot(read, RuntimeError, 360, {})
        read.assert_called_once()

    @patch.object(dedup_guard, 'time')
    def test_retry_limit(self, clock):
        clock.monotonic.return_value = 0
        read = Mock(side_effect=RuntimeError('clients_unavailable'))
        with self.assertRaisesRegex(RuntimeError, 'clients_unavailable'):
            dedup_guard.initial_snapshot(read, RuntimeError, 360, {})
        self.assertEqual(read.call_count, 5)
        self.assertEqual([x.args[0] for x in clock.sleep.call_args_list], [5, 10, 20, 30])


if __name__ == '__main__':
    unittest.main()
