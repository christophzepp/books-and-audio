"""Simulate genuine handover evidence and sub-second transitions. No server calls."""
import datetime as dt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo
from cryptography.fernet import Fernet
import host38, media_plan36
import maintenance22 as m
import host_probe22 as probe
from operations22 import Operations, digest
ZONE=ZoneInfo('Europe/Berlin')
DAY='2026-12-28'
AT=dt.datetime(2026,12,28,22,tzinfo=ZONE).timestamp()


def iso(t):
    return dt.datetime.fromtimestamp(t,ZONE).isoformat()


class Verify(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now=AT-10
        self.ops=Operations(Path(tmp.name),Fernet.generate_key(),lambda:self.now)
        self.cfg=m.validate({**m.DEFAULTS,**media_plan36.preset()})
        self.ops.put('schedule',self.cfg)
        self.snap=dict(backup=False,storage=False,snapraid=False,inflight=True,legacy_active=True,
                       timer_active=True,free_gib=250,heavy_busy=False,busy=['downloads'],
                       execution38=dict(mode='host',session='0'*32,fingerprint=host38.FINGERPRINT),
                       media36_tasks=[t['id'] for t in self.cfg['tasks']],
                       approved_tasks={t['id']:digest(m.template(t)) for t in self.cfg['tasks']})
        self.rows=[]
        self.handoff=True
        self.session_start=AT+2

    def snapshot(self):
        if self.now<self.session_start:
            return dict(self.snap,timestamp=self.now)
        doc=dict(schema=1,run_id='real',status='running',started=iso(self.session_start),phases=self.rows)
        watch={}
        if self.handoff:
            row=dict(key='handoff',v=1,night=DAY,invocation='1'*32,started=AT+1,finished=AT+1.9,
                sha256=digest({k:doc[k] for k in ('run_id','started')}))
            watch['handoff']=row
        return dict(self.snap,timestamp=self.now,**{k:v for k,v in probe.runner(doc,self.now,ZONE,watch=watch).items()
                    if k!='inflight'})

    def tick(self,t,*removals):
        self.now=t
        snap=self.snapshot()
        for key in removals:
            snap.pop(key,None)
        def host(req):
            self.assertEqual(req,{'op':'status'})
            return snap
        with patch('reports22.deliver'):
            m.tick(dict(ops=self.ops,host=host))
        with self.ops.transaction(False) as con:
            self.assertEqual(con.execute('SELECT count(*) FROM runs').fetchone()[0],0)
            return {r['task']:(r['verdict'],r['observed']) for r in con.execute('SELECT * FROM comparisons')}

    def phase(self,name,start,end=None,state=None):
        data=dict(name=name,status=state or ('completed' if end else 'running'),
                  started=iso(start),may_be_running=False)
        if end:
            data['finished']=iso(end)
        self.rows.append(data)

    def replay(self):
        # Reproduce tightly spaced transitions, including several between two
        # successive observations. A positive handover is only a test fixture.
        names=['ta_metadata','ta_thumbnails','tdarr_video','sonarr_files','sportarr_files',
               'radarr_files','whisparr_files','whisparr-v3_files','lidarr_files','jellyfin_library']
        offsets=[(2.44,1825.29),(1825.54,1890.34),(1890.45,3829.59),(3829.85,3841.35),
                 (3841.61,3842.34),(3842.55,3862.26),(3862.47,3868.27),(3868.46,3871.99),
                 (3872.18,3935.51),(3936.47,None)]
        intervals=[(key,AT+start,AT+end if end else None) for key,(start,end) in zip(names,offsets)]
        t=AT-10
        while t<intervals[-1][1]+25:
            self.rows=[]
            for name,start,end in intervals:
                if start<=t:
                    self.phase(name,start,end if end and end<=t else None)
            checks=self.tick(t)
            t+=20
        return checks, [x[0] for x in intervals]

    def test_sub_second_chain(self):
        checks,names=self.replay()
        self.assertEqual(checks, {name:('start','start') for name in ['neutarr_handoff',*names]})

    def test_no_handoff_proof(self):
        self.tick(AT-8)
        self.handoff=False
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8),{})

    def test_absent_end_times(self):
        self.tick(AT-8)
        self.phase('ta_metadata',AT+2.25,AT+5.9)
        self.phase('ta_thumbnails',AT+6.01)
        checks=self.tick(AT+8,'phase_ends40')
        self.assertNotIn('ta_thumbnails',checks)
        self.assertNotIn('ta_metadata',checks)

    def test_same_task_busy_before_only(self):
        self.snap['busy']=['tubearchivist','downloads']
        self.tick(AT-8)
        self.snap['busy']=[]
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8)['ta_metadata'],('wait','start'))
        self.assertEqual(self.tick(AT+12)['ta_metadata'],('wait','start'))

    def test_unavailable_guard(self):
        self.snap['backup']=True
        self.tick(AT-10)
        self.snap['backup']=False
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8),{})

    def test_stale(self):
        self.tick(AT-49)
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8),{})

    def test_session_change(self):
        self.tick(AT-10)
        self.snap['execution38']['session']='f'*32
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8),{})

    def test_no_prior(self):
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8),{})

    def test_partial_or_unknown_queues_cannot_activate(self):
        body=dict(revision=digest(self.cfg))
        ctx=dict(ops=self.ops,host=lambda req:self.snapshot())
        self.snap['compare_only40']=True
        with self.assertRaisesRegex(ValueError,'nur den Vergleich'):
            m.handle('activate',body,ctx)
        self.snap['compare_only40']=False
        for status in (None, {}, dict(sabnzbd='unknown',tidarr='idle'), dict(sabnzbd='busy')):
            self.snap['downloads40']=status
            with self.assertRaisesRegex(ValueError,'Downloadstatus'):
                m.handle('activate',body,ctx)
        self.assertEqual(self.ops.get('schedule')['mode'],'compare')
        self.assertEqual(m._unknown_downloads40(dict(downloads40=dict(sabnzbd='idle',tidarr='busy'))),[])

    def test_tail_needs_real_prior_backup_at_media_completion(self):
        task=next(t for t in self.cfg['tasks'] if t['id']=='neutarr_tail')
        at=AT+4*3600
        starts=['neutarr_tail']
        snap=dict(self.snap,backup_ok=DAY,backup_finished=at-900,media_finished=at-.5,
                  phase_states=dict.fromkeys(starts,'running'),completed={DAY:task['deps']},busy=[])
        for dep in task['deps']:
            snap['phase_states'][dep]='completed'
        snap['phase_ends40']={name:dict(night=DAY,at=at-.5,state='completed') for name in task['deps']}
        prior=dict(plan=m.signature(self.cfg),night=DAY,connected=True,at=at-10)
        before=dict(snap,timestamp=prior['at'])
        before.pop('media_finished')
        prior['forecast40']=m._forecast40(self.cfg,dt.datetime.fromtimestamp(prior['at'],ZONE),before,
                {'neutarr_tail':'wartet auf Abhängigkeit'})
        def transition(state):
            return m._transition40(task,prior,prior['plan'],DAY,state,dict(at=at,night=DAY))
        self.assertEqual(transition(snap),'bereit')
        self.assertIsNone(transition(dict(snap,media_finished=None)))
        self.assertIsNone(transition(dict(snap,media_finished=at+1)))
        self.assertIsNone(transition(dict(snap,backup_finished=at-600)))
        self.assertIsNone(transition(dict(snap,media_finished=at-1000)))

    def test_other_plan(self):
        self.tick(AT-10)
        self.ops.put('schedule',dict(self.cfg,min_free=300))
        self.phase('ta_metadata',AT+2.25)
        self.assertEqual(self.tick(AT+8),{})

    def test_overlap(self):
        self.phase('ta_metadata',AT+2.25,AT+6.5)
        self.phase('ta_thumbnails',AT+6.01)
        with self.assertRaises(ValueError):
            self.tick(AT+8)


if __name__=='__main__':
    unittest.main()
