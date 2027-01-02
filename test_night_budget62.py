"""Regression cases for the Jan 1/2 night. No real clock, requests or media access."""
from datetime import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import night_budget62 as n
from host_plan40.library59 import library_deadline


def at(iso):
    return datetime.fromisoformat('2027-01-0' + ('1' if iso >= '12' else '2')
                                  + 'T' + iso + '+01:00').timestamp()


WINDOW = dict(start=at('22:00'), tdarr_admission_end=at('23:15'), tdarr_encoder_end=at('23:50'),
              tdarr_end=at('00:00'), heavy_end=at('02:30'), finish=at('03:30'))


def budget(start='22:32:12', grant=90, pressure=lambda: False, allowed=lambda: True):
    initial = library_deadline(at(start), grant, WINDOW['tdarr_end'], WINDOW['finish'])
    return n.LibraryBudget(at(start), grant, WINDOW, initial, pressure=pressure, available=allowed)


class LibraryTests(unittest.TestCase):
    def test_running_scan_across_midnight_uses_only_remaining_grant(self):
        b = budget()
        self.assertEqual(b.deadline, at('23:55'))
        b.observe(at('23:54:20'), 85.0)
        self.assertEqual(b.observe(at('23:54:40'), 86.0), at('00:00'))
        b.observe(at('23:59:10'), 96.0)
        self.assertEqual(b.observe(at('23:59:55'), 97.0), at('00:02:12'))
        self.assertEqual(b.steps, 2)
        self.assertEqual(b.observe(at('00:02:12'), 99), at('00:02:12'))

    def test_musicbrainz_cooldown_shortens_step_not_guard(self):
        probe = Mock(return_value=True)
        b = budget(pressure=probe)
        b.observe(at('23:54'), 43.1)
        probe.assert_not_called()
        self.assertEqual(b.observe(at('23:54:32'), 43.2), at('23:57'))
        self.assertTrue(b.summary()['pressure'])
        self.assertEqual(b.observe(at('23:56:40'), 43.2), at('23:57'))
        probe.assert_called_once_with()

    def test_invalid_or_stuck_samples_do_not_extend(self):
        for value in (None, float('nan'), float('inf'), -1, 0, '45', 20, True, 101, 10**400):
            with self.subTest(value=value):
                b = budget()
                b.observe(at('23:54:20'), 20)
                self.assertEqual(b.observe(at('23:54:40'), value), b.initial)
        b = budget()
        b.observe(at('23:52:30'), 22)
        b.observe(at('23:54:30'), 25)
        b.observe(at('23:54:31'), 5)
        b.observe(at('23:54:43'), 25)
        self.assertEqual(b.steps, 0)
        self.assertEqual(b.observe(at('23:55:01'), 26), b.initial)

    def test_lock_or_uncertain_probe_and_short_grants(self):
        for allowed in (lambda: False, Mock(side_effect=OSError), lambda: 1):
            b = budget(allowed=allowed)
            b.observe(at('23:54:00'), 70)
            self.assertEqual(b.observe(at('23:54:35'), 71), b.initial)
            self.assertEqual(b.reason, 'locked')
        for start, minutes, expected in [('22:00', 150, '23:30'), ('22:40', 30, '23:10'),
                                         ('23:50', 90, '01:00'), ('01:30', 90, '02:30'),
                                         ('03:12', 90, '03:30')]:
            self.assertEqual(budget(start, minutes).limit, at(expected))


class AdmissionTests(unittest.TestCase):
    veto = dict(schema=1, stage='tdarr', request_id='an-id', status='deferred',
                reason='playback_preferred', may_be_running=False, idle=True)

    def test_no_second_attempt_after_publication_or_intent(self):
        def can(**kwargs):
            return n.retry_tdarr(dict(self.veto, **kwargs), False, at('22:12'), WINDOW)
        self.assertTrue(can())
        for change in (dict(idle=False), dict(may_be_running=True), dict(processed=0),
                       dict(status='completed'), dict(reason='start_budget_exhausted')):
            self.assertFalse(can(**change))
        self.assertFalse(n.retry_tdarr(self.veto, True, at('22:12'), WINDOW))
        self.assertFalse(n.retry_tdarr(self.veto, False, at('23:10'), WINDOW))

    def test_bounded_wait_and_shutdown(self):
        for stop, idle, until, total, result in [(False, False, 1800, 150, False),
                (True, True, 1800, 0, False), (False, True, 1800, 15, True),
                (False, True, 15, 0, False)]:
            times = [0]
            self.assertIs(n.wait_idle(lambda: idle, until=until, stopped=lambda: stop,
                now=lambda: times[-1], sleep=lambda dt: times.append(times[-1]+dt)), result)
            self.assertEqual(times[-1], total)

    def test_neutarr_cannot_repeat_outside_authorized_slot(self):
        ctx = SimpleNamespace(STOP=False)
        gate = Mock(side_effect=[False, True])
        retry = Mock(side_effect=lambda call, **kw: call())
        def check(end):
            return n.admit_neutarr(ctx, 'tail', gate, lambda name, at: end, lambda: 0, wait=retry)
        self.assertTrue(check(900))
        self.assertEqual(retry.call_args.kwargs['until'], 600)
        self.assertFalse(check(0))
        self.assertEqual(gate.call_count, 2)


class NativeProofTests(unittest.TestCase):
    job = dict(taskName='RescanFolders', interval=1440, id=22,
               lastStartTime='2027-01-01T22:36:00+01:00', lastExecution='2027-01-01T22:37:11+01:00')
    cmd = dict(name='RescanFolders', id=11, status='completed', trigger='scheduled', body={},
               started=job['lastStartTime'], ended=job['lastExecution'], result='successful')
    phase = dict(name='lidarr_files', status='deferred_native_due', may_be_running=False,
                 receipt=dict(stage='lidarr_rescan', state='deferred_native_due', may_be_running=False))

    def evaluate(self, cmds, job=None):
        return n.native_scan([self.job if job is None else job], cmds, at('22:00'), at('02:05'), 22)

    def test_only_one_proven_full_automatic_scan(self):
        self.assertEqual(self.evaluate([self.cmd])['outcome'], 'native_success')
        for job in (dict(id=23), dict(interval=60), dict(taskName='RefreshArtist'),
                    dict(lastStartTime='2027-01-01T20:01:00+01:00')):
            self.assertIsNone(self.evaluate([self.cmd], dict(self.job, **job)))
        for cmds in ([], [self.cmd, dict(self.cmd, id=12)], [dict(self.cmd, trigger='manual')],
                     [dict(self.cmd, body={'folders': ['/music/a']})], [dict(self.cmd, result='failed')],
                     [dict(self.cmd, status='started')], [dict(self.cmd, result='unknown')]):
            self.assertEqual(self.evaluate(cmds)['outcome'], 'native_end_only')

    def test_read_only_probe_never_changes_original_receipt(self):
        cases = [dict(self.phase), dict(self.phase, command_id=140), dict(self.phase, may_be_running=True),
                 dict(self.phase, receipt=dict(self.phase['receipt'], submission_intent=True))]
        chain = SimpleNamespace(record=dict(phases=cases), window=WINDOW, checkpoint=Mock())
        get = Mock(side_effect=[(200, [self.job]), (200, [self.cmd])])
        n.probe_folders(chain, lambda app: get, lambda app: 'same', now=lambda: at('02:00'))
        self.assertEqual([x.args[0] for x in get.call_args_list], ['GET', 'GET'])
        self.assertEqual(cases[0]['native62']['outcome'], 'native_success')
        self.assertEqual(cases[0]['receipt'], self.phase['receipt'])
        self.assertFalse(any('native62' in row for row in cases[1:]))
        self.assertEqual(cases[0]['status'], 'deferred_native_due')

    def test_no_evidence_after_service_restart_or_deadline(self):
        phase = dict(self.phase)
        chain = SimpleNamespace(record=dict(phases=[phase]), window=WINDOW, checkpoint=Mock())
        get = Mock(side_effect=[(200, [self.job]), (200, [self.cmd])])
        n.probe_folders(chain, lambda _: get, Mock(side_effect=['x','y']), now=lambda: at('02:00'))
        self.assertNotIn('native62', phase)
        n.probe_folders(chain, lambda _: get, lambda _: 'same', now=lambda: at('03:29:55'))
        self.assertEqual(get.call_count, 2)

    def test_summary_cannot_export_command_or_private_path(self):
        p = dict(self.phase, native62=self.evaluate([self.cmd]), path='/private/file')
        result = n.summary(dict(phases=[p, dict(name='tdarr_video', status='completed', retry62=True)],
                                 neutarr=dict(tail=dict(status='deferred'))))
        self.assertEqual(result['items'], {'lidarr_files': 'native_success', 'tdarr_video': 'caught_up',
                                          'neutarr_tail':'next_slot'})
        self.assertNotIn('command', repr(result))
        self.assertNotIn('/private', repr(result))


if __name__ == '__main__':
    unittest.main()
