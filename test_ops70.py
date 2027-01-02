"""Beta 70: cross-module checks with isolated receipts, no host access."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

import catalog64
import host67
import managed40
import night65
import night69
import problems68
import server67
import test_catalog64
import test_night69
import test_problems68
import test_receipt59
import test_status59
from host_plan40 import plan40
from operations22 import Operations


class Ops(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def night(self):
        x = self.fixture(test_night69.Night)
        x.db.notify.side_effect = Operations.notify.__get__(x.db)
        self.enterContext(patch.object(managed40, 'write'))
        x.delivery = self.enterContext(patch('reports22.deliver'))
        x.tick = lambda: managed40.tick(x.ctx, x.cfg, dt.datetime.fromtimestamp(x.now, night65.native.ZONE))
        return x

    @staticmethod
    def notices(db, key):
        with db.transaction(False) as con:
            return [r[0] for r in con.execute('select level from notices where k=? order by seq', (key,))]

    @staticmethod
    def jobs(db):
        return {r['job']:r for r in night69.overview(db)['rows'] if r['category']=='job'}

    def test_one_late_recovery_per_proven_execution(self):
        x = self.night()
        for row in x.jobs.values():
            row['status']='failed'
        x.tick()
        for row in x.jobs.values():
            row['status']='done'
        x.tick()
        for job in x.jobs:
            self.assertEqual(self.notices(x.db, 'plan40.'+job), ['critical'])
            self.assertEqual(self.jobs(x.db)[job]['evidence']['status'], 'unverified')
        self.assertIn('phase', [r['category'] for r in night69.overview(x.db)['rows']])
        self.assertNotIn('DO_NOT_SEND', str(night69.overview(x.db)))
        self.assertTrue(any(r['item']['title']=='SnapRAID' and r['state']=='review'
                            for r in problems68.read(x.db)['items'].values()))
        x.snap.update(backup_finished=x.now-300)
        x.status['receipt59']=dict(slot='2026-10-25T04:00',snapraid=dict(status='unchanged',equal=5,changed=0,restarted=1))
        x.tick()
        self.assertEqual(self.notices(x.db,'plan40.stacks-backup'), ['critical','recovered'])
        self.assertEqual(self.notices(x.db,'plan40.snapraid-guard'), ['critical'])
        x.status['receipt59'].update(slot=x.jobs['snapraid-guard']['last_slot'],checked=x.now)
        x.snap['night65']['phases']={k:dict(state='verified') for k in night65.native.ORDER}
        x.snap['night65']['started']-=86400
        x.tick()
        self.assertEqual(self.notices(x.db,'plan40.media-nightly'), ['critical'])
        x.snap['night65']['started']+=86400
        x.tick()
        x.tick()
        for job in x.jobs:
            self.assertEqual(self.notices(x.db, 'plan40.'+job), ['critical','recovered'])
            self.assertEqual(self.jobs(x.db)[job]['state'], 'resolved')
        self.assertTrue(any(r['item']['title']=='SnapRAID' and r['state']=='resolved'
                            for r in problems68.read(x.db)['items'].values()))
        x.now+=76
        self.assertFalse(night69.overview(x.db)['current'])

    def test_evening_receipt_cannot_clear_unconfirmed_media_night(self):
        x=self.night()
        row=x.jobs['media-nightly']
        row.update(status='failed',times=['19:45','22:00'])
        x.tick()
        x.now+=12*3600
        x.status['updated']=x.snap['timestamp']=x.now
        slot=night69._last_slot(x.now,row['times'])
        row.update(status='done',last_slot=slot)
        x.snap['phase_ends40']=dict(neutarr_evening=dict(night=slot[:10],state='completed',at=x.now-60))
        x.tick()
        self.assertEqual(self.jobs(x.db)['media-nightly.evening']['state'],'resolved')
        self.assertEqual(self.notices(x.db,'plan40.media-nightly'),['critical'])
        x.status['updated']-=76
        x.tick()
        self.assertFalse(night69.overview(x.db)['ready'])

    def test_identical_receipts_do_not_rewrite_problem_book(self):
        x=self.night()
        with patch.object(problems68,'observe',wraps=problems68.observe) as observe:
            x.tick()
            x.tick()
            observe.assert_called_once()
            with patch.dict(x.ctx,host=lambda req:self.fail('direct read')):
                self.assertEqual(night69.scan(x.db,x.ctx,{}),night69.overview(x.db)['rows'])
            x.snap['backup_finished']=x.now-700
            x.tick()
            self.assertEqual(observe.call_count,2)

    def test_problem_book_failure_does_not_block_delivery(self):
        x = self.night()
        with patch.object(problems68,'observe',side_effect=ValueError('bad value')):
            x.tick()
        x.delivery.assert_called_once()
        self.assertIn('error',night69.overview(x.db))
        self.assertEqual(self.notices(x.db, 'plan40.evidence'), ['critical'])
        x.tick()
        self.assertEqual(self.notices(x.db, 'plan40.evidence'), ['critical','recovered'])

    def test_daily_counts_include_host_findings_without_plain_text(self):
        x=self.night()
        x.tick()
        facts=night69._summary(x.db,{},dict(x.rules,server='observe'))
        self.assertGreater(facts['unverified'],0)
        self.assertTrue(all(type(facts[k]) is int for k in (
            'problems_open','maintenance_open','unverified','forecasts','delivery_open')))
        self.assertNotIn('delivery_open',night69._summary(x.db,{},x.rules))

    def test_lidarr_unfinished_and_deferred_are_not_success(self):
        x = self.night()
        x.status['receipt59']=dict(slot=x.jobs['snapraid-guard']['last_slot'],
            snapraid=dict(status='unchanged',equal=120,changed=0,restarted=1))
        for state in ('failed','exited','deferred','verified'):
            x.status['receipt59']['lidarr']=dict(status=state)
            x.tick()
            row=self.jobs(x.db)['lidarr_tail']
            self.assertEqual(row['state'], 'resolved' if state=='verified' else 'open')
            case,=[r for r in problems68.read(x.db)['items'].values() if r['item']['key']==row['key']]
            self.assertEqual(case['state'], 'resolved' if state=='verified' else 'review')

    def test_journal_requires_exact_invocation_and_both_workers(self):
        x=self.fixture(test_receipt59.Proof)
        x.unit.update(InvocationID='a'*32,ExecMainPID='113')
        one=dict(mode='apply',matched=2,verified=2,removed=2,excluded=0,eligible_paths=4,status='ok')
        two=dict(mode='--apply',worker='snapshots179',confirmed=1,removed=1,protected=1,stale=0,status='ok')
        def line(msg,**options):
            record=dict(_SYSTEMD_UNIT=plan40.LIDARR59,_SYSTEMD_INVOCATION_ID='a'*32,_PID='113',
                        _TRANSPORT='stdout',__REALTIME_TIMESTAMP=str((x.slot+390)*1000000),MESSAGE=json.dumps(msg))
            return json.dumps(dict(record,**options)).encode()+b'\n'
        with patch.object(plan40.subprocess,'run') as read:
            for body,expected in [(line(one)+line(two),'verified'),
                                   (line(one),'exited'),
                                   (line(one)+line(dict(two,status='deferred')),'deferred'),
                                   (line(one)+line(dict(two,removed=0)),'exited'),
                                   (line(one)+line(two,_SYSTEMD_INVOCATION_ID='b'*32),'exited'),
                                   (line(one)+line(two,__REALTIME_TIMESTAMP='1'),'exited'),
                                   (line(one)+line(two)+line(two),'exited')]:
                read.return_value.stdout=body
                self.assertEqual(x.sample()['lidarr']['status'],expected)
            x.unit['InvocationID']=''
            read.return_value.stdout=line(one)+line(two)
            self.assertEqual(x.sample()['lidarr']['status'],'verified')
            read.return_value.stdout=line(one)+line(two,_PID='1')
            self.assertEqual(x.sample()['lidarr']['status'],'exited')
        z=self.fixture(test_status59.ReceiptStatus)
        z.child.update(status='verified',verified=2,removed=2,confirmed=1)
        self.assertEqual(z.status()['lidarr'],z.child)
        z.child['confirmed']=False
        self.assertIsNone(z.status()['lidarr'])

    def test_host_history_and_matching_result_only(self):
        x=self.night()
        h=self.fixture(test_problems68.LocalHost)
        host67.save_state(h.job,'failed','rollback')
        host67.save_state(dict(h.job,id='another'),'resolved','OK')
        def scan():
            reply=host67.inspect()
            # Simulated host clock in the fixture.
            for item in [reply['last'],*reply['history']]:
                item['at']=x.now
            with patch.object(server67,'host',return_value=reply):
                return [r for r in server67.scan(x.db,x.ctx,{}) if r.get('category')=='host']
        items=scan()
        self.assertEqual([r['state'] for r in items],['resolved','open'])
        failed=items[1]['key']
        host67.save_state(dict(h.job,version='different'),'resolved','OK')
        self.assertEqual(next(r for r in scan() if r['key']==failed)['state'],'open')
        host67.save_state(h.job,'resolved','OK')
        self.assertEqual(next(r for r in scan() if r['key']==failed)['state'],'resolved')
        host67.save_state(dict(h.job,id='interrupted'),'running','reserved')
        self.assertEqual(host67.inspect()['last']['state'],'uncertain')
        self.assertEqual(scan()[0]['state'],'open')

    def test_legacy_host_error_creates_case_without_inventory_incidents(self):
        x=self.night()
        for state in ('failed','uncertain'):
            with patch.object(server67,'status',return_value=dict(
                    components=[],checks=[],backups=[],connected=True,last=dict(state=state,message='raw private'))):
                row,=server67.scan(x.db,x.ctx,{})
                self.assertEqual(row['state'],'open')
                self.assertNotIn('raw private',str(row))

    def test_config_and_folder_recover_only_against_current_evidence(self):
        x=self.fixture(test_catalog64.Catalog)
        cfg=dict(problems68.DEFAULT,catalog='observe')
        x.db.put(problems68.CONFIG,cfg)
        base=dict(service='sonarr',profile='arr',jelly='jf',parent=9)
        rows=[catalog64.issue('Test',code,'test',ref) for code,ref in (
            ('config',{}),('folder',base),('partial',base),('empty',base),('folder',dict(base,parent=10)))]
        problems68.observe(x.db,'catalog',rows,cfg)
        def resolved():
            return {r['key'] for r in catalog64.scan(x.db,x.ctx,cfg) if r.get('state')=='resolved'}
        with patch.object(catalog64,'jelly_rows',return_value=([],False)):
            self.assertEqual(resolved(),{r['key'] for r in [rows[1],rows[3]]})
        self.assertEqual(resolved(),{r['key'] for r in rows[:-1]})


if __name__ == '__main__':
    unittest.main()
