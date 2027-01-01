"""Read-only Kopia proof after systemd garbage collection. No real host calls."""
import datetime as dt
import json
import subprocess
import unittest
from unittest.mock import patch, Mock

import host_live40 as live
import host_probe22 as probe
from test_probe36 import backup

BOOT = '1' * 32
CFG = dict(backup_receipt='/var/lib/stacks-backup/last-success.json',
           guards=dict(backup=live.BACKUP_UNIT), stack_root='/opt/stacks')
UNIT = dict(LoadState='loaded', Id=live.BACKUP_UNIT, Type='oneshot', MainPID='0',
            ExecMainStartTimestamp='', ExecMainExitTimestamp='', InvocationID='', Job='',
            NeedDaemonReload='no', ActiveState='inactive', ExecMainStatus='0', Result='success')
MIDNIGHT = int(dt.datetime(2027, 1, 1, tzinfo=live.ZONE).timestamp())
NOW = MIDNIGHT + 11 * 3600
PROOF = dict(backup(), started='2027-01-01T01:30:05.462950+01:00',
             finished='2027-01-01T02:10:35.501552+01:00')


def record(message_id, second, **extra):
    return dict(_UID='0', _PID='1', _COMM='systemd', _TRANSPORT='journal', _BOOT_ID=BOOT,
                INVOCATION_ID='a' * 32, UNIT=live.BACKUP_UNIT, MESSAGE_ID=message_id,
                __REALTIME_TIMESTAMP=str((MIDNIGHT+second)*10**6),
                __MONOTONIC_TIMESTAMP=str(second*10**6), **extra)


EVENTS = [
    record(live.STARTING, 5405, JOB_ID='778', JOB_TYPE='start'),
    record(live.SUCCESS, 7836),
    record(live.STARTED, 7837, JOB_ID='778', JOB_TYPE='start', JOB_RESULT='done'),
    record(live.RESOURCES, 7838),
]


def lines(events):
    return [json.dumps(row) for row in events]


def finished(proof=PROOF, unit=UNIT, now=NOW, journal=live.backup_journal, cfg=CFG):
    return probe._backup_finished(cfg, proof, unit, now, live.ZONE, journal)


class Backup60(unittest.TestCase):
    def setUp(self):
        for name in ('subprocess.run', 'subprocess.Popen', 'socket.socket'):
            self.enterContext(patch(name, side_effect=AssertionError('unexpected host operation')))
        self.query = self.enterContext(patch.object(live.host22, 'call', return_value='\n'.join(lines(EVENTS))))
        self.read = self.enterContext(patch.object(live.Path, 'read_text', return_value=BOOT + '\n'))
        self.unit = self.enterContext(patch.object(probe, 'service', return_value=UNIT))

    def test_only_authenticated_complete_job_and_backup_confirm_success(self):
        self.assertEqual(finished(), MIDNIGHT + 7837)
        args = self.query.call_args.args[0]
        self.assertEqual(args[0], '/usr/bin/journalctl')
        self.assertTrue({'--system', '--boot=0', '_UID=0', '_PID=1', 'UNIT='+live.BACKUP_UNIT,
                         '--since=@'+str(MIDNIGHT), '--lines=33'} <= set(args))
        fields, = [v for v in args if v.startswith('--output-fields=')]
        self.assertNotIn('MESSAGE', fields.split('=')[1].split(','))
        self.assertEqual(self.query.call_args.kwargs['timeout'], 1)
        self.unit.assert_called_once_with(live.BACKUP_UNIT)
        for key, value in (('status', 'partial'), ('anytype_initial_recovery_error', 'error'),
                           ('anytype_backup', {'status':'failed'}), ('source', '/other'),
                           ('snapshot_ids', []), ('document_snapshot_ids', []),
                           ('nextcloud_snapshot_ids', []), ('containers', False),
                           ('document_error', 'failure'), ('nextcloud_error', 'failure'),
                           ('started', MIDNIGHT + 5404), ('started', MIDNIGHT + 5466),
                           ('finished', MIDNIGHT + 7800 - 200), ('finished', MIDNIGHT + 7837.5)):
            self.assertIsNone(finished(dict(PROOF, **{key:value})), key)

    def test_no_fallback_for_mixed_or_stale_times_non_native_or_later_night(self):
        native = dict(UNIT, ExecMainStartTimestamp='@'+str(MIDNIGHT + 5405),
                      ExecMainExitTimestamp='@'+str(MIDNIGHT + 7836))
        self.assertEqual(finished(unit=native), MIDNIGHT + 7836)
        for key in ('ExecMainStartTimestamp', 'ExecMainExitTimestamp'):
            with self.assertRaises((ValueError, KeyError)):
                finished(unit=dict(native, **{key:''}))
        for key, value in (('Result','exit-code'), ('ActiveState','active'), ('LoadState','missing'),
                           ('ExecMainStatus','1')):
            self.assertIsNone(finished(unit=dict(UNIT, **{key:value})))
        for key, value in (('Id','other.service'), ('MainPID','1'), ('Job','77'), ('Type','simple'),
                           ('NeedDaemonReload','yes'), ('InvocationID','a'*32)):
            with self.assertRaises(ValueError):
                finished(unit=dict(UNIT, **{key:value}))
        for cfg in (dict(CFG, backup_receipt='/tmp/last-success.json'),
                    dict(CFG, guards={'backup':'other.service'})):
            with self.assertRaises(ValueError):
                finished(cfg=cfg)
        with self.assertRaises(ValueError):
            finished(journal=None)
        for now in (MIDNIGHT+12*3600, MIDNIGHT+86400+3*3600, MIDNIGHT+7600):
            self.assertIsNone(finished(now=now))
        self.query.assert_not_called()

    def test_unavailable_stale_or_ambiguous_evidence_stays_unknown(self):
        for rows in ([], EVENTS[:2], EVENTS[1:], EVENTS*2, EVENTS[:1]+EVENTS[2:],
                     EVENTS+EVENTS[:1], EVENTS + [EVENTS[-1]]*29, EVENTS[::-1]):
            with self.assertRaises(ValueError):
                live.journal_times(lines(rows), BOOT, MIDNIGHT, NOW)
        for index, key, value in (
            (0,'_PID','2'), (2,'_UID','1000'), (1,'_COMM','logger'), (1,'_TRANSPORT','syslog'),
            (1,'_BOOT_ID','2'*32), (0,'UNIT','other.service'), (1,'INVOCATION_ID','e'*32),
            (2,'JOB_ID','779'), (2,'JOB_TYPE','restart'), (2,'JOB_RESULT','failed'),
            (0,'JOB_RESULT','done'), (3,'MESSAGE_ID','f'*32),
            (2,'__MONOTONIC_TIMESTAMP','55'), (2,'__REALTIME_TIMESTAMP',str((NOW+1)*10**6))):
            rows = list(EVENTS)
            rows[index] = dict(rows[index], **{key:value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                live.journal_times(lines(rows), BOOT, MIDNIGHT, NOW)
        duplicate = lines(EVENTS)
        duplicate[0] = '{"_UID":"1",' + duplicate[0][1:]
        with self.assertRaises(ValueError):
            live.journal_times(duplicate, BOOT, MIDNIGHT, NOW)
        self.unit.return_value = dict(UNIT, ActiveState='activating')
        with self.assertRaises(ValueError):
            finished()
        self.query.side_effect = subprocess.TimeoutExpired('journalctl', 1)
        with self.assertRaises(ValueError):
            finished()

    def test_snapshot_uses_validated_fallback_only_for_read_only_profile(self):
        cfg = dict(CFG, resources='live40', night_report='night')
        def read(name):
            return {'live40':{'timestamp':NOW-1, 'busy':[], 'heavy_busy':False},
                    'night':{}, CFG['backup_receipt']:PROOF}[name]
        def snapshot(**extra):
            with patch.object(probe, 'runner', return_value={'inflight': False}):
                return probe.snapshot(cfg, NOW, read, Mock(return_value=UNIT), **extra)
        self.assertNotIn('backup_finished', snapshot())
        state = snapshot(backup_journal=live.backup_journal)
        self.assertEqual(state['backup_ok'], '2026-12-31')
        self.assertEqual(state['backup_finished'], MIDNIGHT+7837)
        for secret in (BOOT, EVENTS[0]['INVOCATION_ID'], 'sample-capture', '/opt/stacks', 'JOB_ID'):
            self.assertNotIn(secret, json.dumps(state))
        self.query.side_effect = subprocess.CalledProcessError(1, 'journalctl')
        self.assertNotIn('backup_finished', snapshot(backup_journal=live.backup_journal))


if __name__ == '__main__':
    unittest.main()
