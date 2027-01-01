"""Offline evidence fixtures. No service is contacted or started."""
import copy
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from host_plan40 import plan40 as p


def diff(equal=123, **changes):
    return dict(dict.fromkeys(('added','removed','updated','moved','copied','restored'),0),
                equal=equal,exit='diff' if changes else 'equal',**changes)


class Proof(unittest.TestCase):
    def setUp(self):
        self.slot=int(p.dt.datetime(2027,1,1,4,tzinfo=p.ZONE).timestamp())
        self.now=self.slot+3600
        self.run=p.GUARD59/'runs'/'20270101T040100'
        self.g=dict(status='synchronized',action='sync',at=self.slot+60.2,blockers=[],
                    run=str(self.run),summary=diff(118,added=5,moved=1))
        self.tx=dict(action='cycle',phase='complete',outcome='synchronized',
                     started_at=self.slot+4.1,completed_at=self.slot+380.4,guard_result=self.g,
                     targets=['private-a','private-b'],stopped=['private-b','private-a'],
                     restarted=['private-a','private-b'])
        self.native=dict(status='clean',returncode=0,counters=dict(error_file=0,error_io=0,error_data=0))
        self.post=dict(at=self.slot+319,summary=diff(),scan=[])
        self.docs={p.STORAGE59/'latest.json':self.tx,self.run/'result.json':self.g,
                   self.run/'native-outcome.json':self.native,self.run/'post-sync-diff.json':self.post}
        self.unit=dict(Id=p.LIDARR59,LoadState='loaded',Type='oneshot',ActiveState='inactive',
                       Result='success',ExecMainStatus='0',ExecMainStartTimestamp='@%s.75'%(self.slot+381),
                       ExecMainExitTimestamp='@%s'%(self.slot+475))
        for stub in (patch.object(p,'record59',side_effect=self.docs.__getitem__),
                     patch.object(Path,'lstat',side_effect=FileNotFoundError()),
                     patch.object(p,'system',side_effect=self.system),
                     patch.object(p,'start',side_effect=AssertionError('dispatch'))):
            stub.start()
            self.addCleanup(stub.stop)
        self.reader=p.Receipts59()

    def system(self,*args):
        self.assertEqual(args[:3],('--timestamp=unix','show',p.LIDARR59))
        self.assertEqual(len(args),4)
        self.assertTrue(args[3].startswith('--property='))
        return ''.join(k+'='+v+'\n' for k,v in self.unit.items())

    def sample(self):
        self.reader.sample(self.slot,self.now)
        return self.reader.latest

    def report(self):
        clock=p.seed(self.slot-1)
        clock['jobs'][p.ARRAY].update(at=self.slot,status='done')
        return p.Controller(clock,{}).report(self.now,dict(active=True,jobs=dict.fromkeys(p.SLOTS,True)))

    def test_exact_public_schema_and_no_effect_on_existing_report(self):
        proof=self.sample()
        self.assertEqual(proof,dict(slot='2027-01-01T04:00',checked=self.now,
            snapraid=dict(status='synchronized',started=self.slot+4,finished=self.slot+380,
                          changed=6,equal=123,restarted=2),
            lidarr=dict(status='exited',started=self.slot+381,finished=self.slot+475)))
        self.reader.last=p.time.monotonic()
        before=self.report()
        after=copy.deepcopy(before)
        self.reader.attach(after)
        self.assertLess(len(p.encoded(after)),8192)
        self.assertEqual(after.pop('receipt59'),proof)
        self.assertEqual(before,after)
        p.start.assert_not_called()

    def test_unchanged_and_completed_oneshot(self):
        self.g['status']=self.tx['outcome']='unchanged'
        self.g['summary']=diff()
        self.tx['targets'].append('private-job')
        self.tx['naturally_completed']=['private-job']
        del self.docs[self.run/'native-outcome.json']
        del self.docs[self.run/'post-sync-diff.json']
        row=self.sample()['snapraid']
        self.assertEqual((row['status'],row['changed'],row['restarted']),('unchanged',0,2))
        self.g['summary']=diff(updated=1)
        self.assertIsNone(self.sample()['snapraid'])

    def test_absence_or_ambiguity_never_claims_verified_parity(self):
        for obj,key,bad in (
            (self.tx,'phase','sync'),(self.tx,'action','retry'),(self.tx,'started_at',self.slot-1),
            (self.tx,'invocation_id','0'*32),
            (self.tx,'completed_at',self.now+1),(self.tx,'started_at',float('nan')),
            (self.tx,'targets',['private-b']),(self.tx,'restarted',['private-b','private-b']),
            (self.tx,'restore_error','private'),(self.tx,'restore_failures',{'private':True}),
            (self.g,'status','blocked'),(self.g,'blockers',['private']),
            (self.g,'run','/untrusted/20270101T040100'),(self.g,'run',str(self.run.parent/'..')),
            (self.native,'returncode',False),(self.native['counters'],'error_file',1),
            (self.native,'status','interrupted'),(self.post,'scan',['private']),
            (self.post,'at',self.slot),(self.post,'summary',diff(removed=1)),
            (self.post['summary'],'added',False),(self.post['summary'],'exit','diff'),
            (self.g['summary'],'moved',-1),(self.g['summary'],'added',1.0)):
            with self.subTest(field=key,value=bad),patch.dict(obj,{key:bad}):
                result=self.sample()
                self.assertIsNone(result['snapraid'])
                self.assertEqual(result['lidarr']['status'],'exited')
        with patch.dict(self.docs,{self.run/'result.json':dict(self.g,status='unchanged')}):
            self.assertIsNone(self.sample()['snapraid'])
        for name in ('active.json','scrub-inflight.json','retry.json','inflight-v2.json'):
            def marker(path):
                if path.name!=name: raise FileNotFoundError()
            with patch.object(Path,'lstat',marker):
                self.assertIsNone(self.sample()['snapraid'])

    def test_followup_times_and_result_are_independent(self):
        with patch.dict(self.unit,ActiveState='failed',Result='exit-code',ExecMainStatus='1'):
            receipt=self.sample()
            self.assertEqual(receipt['lidarr']['status'],'failed')
            self.assertEqual(receipt['snapraid']['status'],'synchronized')
        with patch.dict(self.unit,ActiveState='activating',ExecMainExitTimestamp=''):
            self.assertEqual(self.sample()['lidarr'],dict(status='running',started=self.slot+381,finished=0))
        for changes in (dict(ExecMainStartTimestamp='@%d'%(self.slot+350)),
                        dict(ExecMainStartTimestamp='@%d'%(self.slot-86000)),
                        dict(ExecMainStartTimestamp='@%d'%(self.slot+1900),ExecMainExitTimestamp='@%d'%(self.slot+1901)),
                        dict(ExecMainExitTimestamp='@%d'%(self.now+1)),
                        dict(ExecMainExitTimestamp='@%d'%(self.slot+370)),
                        dict(ExecMainStatus='30'),dict(LoadState='not-found'),dict(Id='other.service'),
                        dict(ActiveState='failed',Result='unknown')):
            with self.subTest(changes=changes),patch.dict(self.unit,changes):
                receipt=self.sample()
                self.assertIsNone(receipt['lidarr'])
                self.assertEqual(receipt['snapraid']['status'],'synchronized')

    def test_unavailable_evidence_is_optional_and_old_samples_expire(self):
        self.sample()
        self.reader.last=p.time.monotonic()
        for delta in (-1,181,86400):
            row=self.report()
            row['updated']+=delta
            self.reader.attach(row)
            self.assertNotIn('receipt59',row)
        with patch.object(p,'system',side_effect=TimeoutError),patch.object(p,'record59',side_effect=OSError):
            self.assertIsNone(self.sample())
        row=self.report()
        self.reader.attach(row)
        self.assertEqual(row,self.report())

    def test_receipt_refresh_alone_never_rewrites_the_clock_or_generates_plan_logs(self):
        agent=p.Controller(p.seed(self.slot-1),{})
        self.sample()
        self.reader.last=p.time.monotonic()
        first=self.report()
        second=dict(self.report(),updated=self.now+5)
        third=dict(self.report(),updated=self.now+25)
        with patch.object(p,'Receipts59',return_value=self.reader),\
             patch.object(p.Controller,'cycle',side_effect=[first,second,third]),\
             patch.object(p.time,'time',side_effect=[self.now,self.now+5,self.now+25]),\
             patch.object(p,'write') as write,patch('builtins.print') as log:
            def wait(_):
                if 'receipt59' in third:
                    raise EOFError
                self.reader.latest=dict(self.reader.latest,checked=self.now+5)
            with patch.object(p.time,'sleep',side_effect=wait),self.assertRaises(EOFError):
                agent.loop()
            self.assertEqual(len(write.call_args_list),2)
            self.assertTrue(all(call.args[0]==p.VISIBLE for call in write.call_args_list))
            self.assertEqual(p.decode(write.call_args.args[1])['receipt59']['checked'],self.now+5)
            log.assert_called_once()

    def test_busy_or_imminent_service_does_not_launch_sampler(self):
        with patch.object(p.threading,'Thread') as worker:
            for changes in (dict(status='running'),dict(status='pending'),dict(status='started'),
                            dict(next=self.now+30)):
                row=self.report()
                row['jobs'][p.MEDIA].update(changes)
                self.reader.attach(row)
            row=self.report()
            row['jobs'][p.ARRAY]['status']='failed'
            self.reader.attach(row)
            worker.assert_not_called()
            worker.side_effect=RuntimeError('out of threads')
            row=self.report()
            self.reader.attach(row)
            self.assertEqual(row,self.report())

    def test_single_background_sample_without_scheduler_wait(self):
        entered,release=threading.Event(),threading.Event()
        def delayed(*args):
            entered.set()
            release.wait(5)
        with patch.object(self.reader,'sample',side_effect=delayed) as work,patch.object(p.time,'monotonic',return_value=1) as tick:
            try:
                self.reader.attach(self.report())
                self.assertTrue(entered.wait(2))
                tick.return_value=61
                self.reader.attach(self.report())
                work.assert_called_once()
            finally:
                release.set()
                self.reader.worker.join(2)
            tick.return_value=60
            self.reader.attach(self.report())
            work.assert_called_once()
            tick.return_value=61
            self.reader.attach(self.report())
            self.reader.worker.join(2)
            self.assertEqual(work.call_count,2)


class Files(unittest.TestCase):
    def test_no_links_foreign_files_or_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            path=root/'proof.json'
            path.write_bytes(b'{"x":1}')
            path.chmod(0o600)
            original=os.fstat
            owner,device=0,path.stat().st_dev
            def simulate(fd):
                s=original(fd)
                directory=stat.S_ISDIR(s.st_mode)
                return type('Stat',(),dict(st_mode=s.st_mode&~0o022 if stat.S_ISDIR(s.st_mode) else s.st_mode,
                    st_dev=s.st_dev if directory else device,st_uid=0 if directory else owner,
                    st_gid=0,st_size=s.st_size,st_nlink=s.st_nlink,st_ctime_ns=s.st_ctime_ns))
            with patch.object(p,'STATE',root),patch.object(os,'fstat',side_effect=simulate):
                self.assertEqual(p.record59(path),dict(x=1))
                owner=1000
                with self.assertRaises(ValueError): p.record59(path)
                owner=0
                device+=1
                with self.assertRaises(ValueError): p.record59(path)
                device-=1
                path.chmod(0o666)
                with self.assertRaises(ValueError): p.record59(path)
                path.chmod(0o600)
                link=root/'other'
                link.symlink_to(path)
                with self.assertRaises(OSError): p.record59(link)
                alias=root/'parent'
                alias.symlink_to(root)
                with self.assertRaises(OSError): p.record59(alias/path.name)
                path.write_bytes(b'{"x":1,"x":1}')
                with self.assertRaises(ValueError): p.record59(path)
