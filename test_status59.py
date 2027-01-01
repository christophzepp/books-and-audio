"""Public status for an independently attested daily array and its follower."""
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
import managed40 as m
from test_managed40 import receipt


class ReceiptStatus(unittest.TestCase):
    def setUp(self):
        self.slot=int(dt.datetime(2027,1,1,4,0,tzinfo=ZoneInfo('Europe/Berlin')).timestamp())
        self.now=self.slot+18000
        self.doc=receipt(self.now)
        slot='2027-01-01T04:00'
        self.doc['jobs']['snapraid-guard'].update(last_slot=slot,status='done')
        self.snap=dict(status='synchronized',started=self.slot+1,finished=self.slot+380,
                       equal=12345,changed=12,restarted=4)
        self.child=dict(status='failed',started=self.slot+381,finished=self.slot+390)
        self.proof=dict(slot=slot,checked=self.now-7,snapraid=self.snap,lidarr=self.child)
        self.doc['receipt59']=self.proof
        self.file=Path(self.enterContext(tempfile.TemporaryDirectory()))/'plan40.json'
        self.enterContext(patch.object(m,'RECEIPT',self.file))

    def status(self):
        self.file.write_text(json.dumps(self.doc))
        self.file.chmod(0o640)
        result=m.read(self.now,dict(mode='active',paused=False,zone='Europe/Berlin'),os.geteuid())
        self.assertTrue(result['ready'])
        return result.get('receipt59')

    def test_child_failure_cannot_turn_parity_into_failure(self):
        self.assertEqual(self.status(),self.proof)
        self.child.update(path='sample-path',debug='private')
        self.snap.update(detail='internal')
        self.assertNotIn('private',str(self.status()))
        self.assertNotIn('internal',str(self.status()))
        self.assertNotIn('sample-path',str(self.status()))

    def test_zero_exit_is_only_process_evidence(self):
        self.child.update(status='exited')
        self.assertEqual(self.status()['lidarr']['status'],'exited')
        self.child.update(status='running')
        self.assertIsNone(self.status()['lidarr'])
        self.child.update(finished=0)
        self.assertEqual(self.status()['lidarr'],self.child)

    def test_independent_inputs(self):
        self.snap.update(equal=True)
        self.assertIsNone(self.status()['snapraid'])
        self.assertEqual(self.status()['lidarr'],self.child)
        self.snap.update(equal=12,status='unchanged')
        self.assertIsNone(self.status()['snapraid'])
        self.snap.update(changed=0)
        self.child.update(started=self.slot+5)
        self.assertEqual(self.status()['snapraid'],self.snap)
        self.assertIsNone(self.status()['lidarr'])

    def test_bad_optional_receipt_never_disables_scheduler(self):
        for invalid in [None, [], 'invalid', {},dict(self.proof,checked=self.now+2),
                        dict(self.proof,checked=self.now-181),dict(self.proof,slot='2026-12-31T04:00')]:
            self.doc['receipt59']=invalid
            self.assertIsNone(self.status())
        self.doc.pop('receipt59')
        self.assertIsNone(self.status())

    def test_last_slot_is_not_always_today(self):
        self.now=self.slot+23*3600
        self.doc['updated']=self.proof['checked']=self.now
        self.assertEqual(self.status(),self.proof)
        self.now+=3600
        self.doc['updated']=self.proof['checked']=self.now
        self.assertIsNone(self.status())

    def test_only_completed_call(self):
        self.doc['jobs']['snapraid-guard']['status']='failed'
        self.assertIsNone(self.status())
