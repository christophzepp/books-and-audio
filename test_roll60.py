"""Simulate offline event + periodic scan handover proof."""
import datetime as dt
import json
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from host_plan40 import books_audio_roll60 as roll

STAMP = 1800000000
AT = STAMP * roll.NS
SOURCE = 'sha256:' + 'a' * 64
TARGET = 'sha256:' + 'b' * 64
NAMES = list(roll.SERVICES)
BOOT = 'a' * 32


def iso(offset):
    return dt.datetime.fromtimestamp(STAMP+offset, dt.timezone.utc).isoformat()


def old(name):
    return dict(id=str(NAMES.index(name)+1)*64, started=iso(-100))


def permit():
    return dict(issued=AT-20*roll.NS, boot=BOOT, source=SOURCE, target=TARGET,
                old={name:old(name) for name in NAMES})


def attrs(name):
    return {'com.docker.compose.project':roll.PROJECT,
            'com.docker.compose.service':roll.SERVICES[name], 'com.docker.compose.oneoff':'False',
            'name':name, 'exitCode':'143'}


def container(name, fresh=False, code=143):
    return dict(Name='/'+name, Id='e'*64 if fresh else old(name)['id'], Image=TARGET if fresh else SOURCE,
                Config=dict(Labels=attrs(name)), Created=iso(5 if fresh else -150), RestartCount=0,
                State=dict(Status='running' if fresh else 'exited', ExitCode=0 if fresh else code,
                           Running=fresh, StartedAt=iso(6 if fresh else -100), FinishedAt=iso(3),
                           Health={'Status':'healthy'} if name != NAMES[-1] else {},
                           OOMKilled=False, Paused=False, Restarting=False, Dead=False))


class Handover(unittest.TestCase):
    def setUp(self):
        for name in ('subprocess.run', 'subprocess.Popen', 'socket.socket'):
            self.enterContext(patch(name, side_effect=AssertionError('unexpected host operation')))
        self.marker = permit()
        self.trigger = TARGET.encode()
        self.clock = AT+10*roll.NS
        self.start = AT
        self.enterContext(patch.object(roll.time, 'time_ns', side_effect=lambda:self.clock))
        self.enterContext(patch.object(roll.Path, 'lstat', return_value=SimpleNamespace(
            st_mode=stat.S_IFDIR | 0o711, st_uid=0)))
        self.enterContext(patch.object(roll.Path, 'read_text', return_value=BOOT))
        def read(path, uid):
            if path.name == 'permit.json' and uid == 0:
                return json.dumps(self.marker).encode(), SimpleNamespace(st_ctime_ns=self.marker['issued'])
            self.assertEqual((path.name,uid), ('start',1000))
            return self.trigger, SimpleNamespace(st_ctime_ns=self.start, st_mtime_ns=self.start)
        self.enterContext(patch.object(roll, 'read', side_effect=read))
        self.db = {}
        self.emit = Mock()

    def reconcile(self, inspect):
        roll.reconcile(self.db.get, self.db.__setitem__, inspect, self.emit)

    def removed(self, name, ident=None, labels=None, when=AT):
        return roll.removed(name, ident or old(name)['id'], labels or attrs(name), when, self.db.__setitem__)

    def test_removed_143_and_observed_stop_wait_for_expected_healthy_replacements(self):
        for name in NAMES:
            self.assertTrue(self.removed(name))
            self.assertTrue(roll.transition(container(name), self.db.__setitem__))
            self.assertTrue(roll.transition(container(name, code=0), self.db.__setitem__))
            self.assertTrue(roll.waiting(name, self.db.get))
        self.reconcile(lambda _:None)
        self.emit.assert_not_called()
        self.reconcile(lambda name:container(name, fresh=True))
        self.emit.assert_not_called()
        self.assertFalse(any(self.db.values()))

    def test_invalid_signal_boot_clock_or_wrong_instance_preserves_alerts(self):
        name = NAMES[0]
        self.assertFalse(self.removed(name, ident='e'*64))
        self.assertFalse(self.removed(name, when=AT-1))
        self.assertFalse(self.removed(name, when=AT+11*roll.NS))
        for key, value in (('exitCode','137'), ('exitCode','1'), ('com.docker.compose.oneoff','True'),
                           ('com.docker.compose.service','other'), ('com.docker.compose.project','other')):
            self.assertFalse(self.removed(name, labels={**attrs(name), key:value}))
        for key, value in (('boot','changed'), ('issued',AT-roll.ARM-1), ('target', SOURCE),
                           ('source',TARGET), ('old',{})):
            self.marker = dict(permit(), **{key:value})
            self.assertFalse(self.removed(name), key)
        self.marker = permit()
        self.trigger = b''
        self.assertFalse(self.removed(name))
        self.trigger = TARGET.encode()
        self.clock = AT+roll.STOP+1
        self.assertFalse(self.removed(name, when=self.clock))
        self.clock = AT+roll.READY+1
        self.assertFalse(self.removed(name))
        self.assertFalse(self.db)

    def test_alert_if_db_fails_oom_restart_or_unknown_exit(self):
        name = NAMES[0]
        for key, value in (('OOMKilled',True), ('Restarting',True), ('Paused',True), ('Dead',True),
                           ('Health',{'Status':'unhealthy'}), ('ExitCode',137), ('ExitCode',1),
                           ('StartedAt',iso(-60)), ('FinishedAt',iso(-1))):
            c = container(name)
            c['State'][key] = value
            self.assertFalse(roll.transition(c, self.db.__setitem__),key)
        for key, value in (('RestartCount',1), ('Image',TARGET), ('Id','9'*64), ('Name','/other')):
            self.assertFalse(roll.transition(dict(container(name), **{key:value}), self.db.__setitem__))
        self.assertFalse(roll.removed(name, old(name)['id'], attrs(name), AT, Mock(side_effect=OSError())))
        self.assertFalse(self.db)

    def test_prefixed_new_container_still_requires_health(self):
        name = NAMES[0]
        c = container(name, fresh=True)
        c['Name'] = '/'+old(name)['id'][:12]+'_'+name
        c['State']['Status'] = 'created'
        self.assertTrue(roll.transition(c, self.db.__setitem__))
        c['Name'] = '/'+name
        c['State'].update(Status='running', Health={'Status':'starting'})
        self.assertTrue(roll.transition(c, self.db.__setitem__))
        self.clock = AT+roll.READY+1
        self.reconcile(lambda _:c)
        self.emit.assert_called_once()
        self.assertEqual(self.emit.call_args.args[-1], 4)
        self.reconcile(lambda _:c)
        self.emit.assert_called_once()

    def test_no_delivery_credit_for_missing_watcher_wrong_image_missing_health_or_downtime(self):
        name = NAMES[0]
        valid = container(name, fresh=True)
        for case in (None, dict(valid, Image=SOURCE), dict(valid, RestartCount=1), container(name),
                     dict(valid, State=dict(valid['State'], Health={})),
                     dict(valid, State=dict(valid['State'], Health={'Status':'unhealthy'}))):
            self.clock = AT + 10*roll.NS
            self.assertTrue(self.removed(name))
            self.clock = AT + roll.READY + 1
            self.reconcile(lambda _:case)
            self.emit.assert_called_once()
            self.emit.reset_mock()


if __name__ == '__main__':
    unittest.main()
