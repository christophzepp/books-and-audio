"""Cross-module checks for incidents, catalog validation and AI/MCP status."""
import datetime as dt
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet
import ai22, attention49, dav26, managed40, mcp22, media69, overview70, problems68, reports22, runtime22, server67
import test_69_ai, test_catalog57, test_night69, test_sync70
from operations22 import Operations


class Links(unittest.TestCase):
    def fixture(self, cls):
        obj = cls()
        self.addCleanup(obj.doCleanups)
        obj.setUp()
        return obj

    def test_08_transient_error_recovers_only_on_original_binding(self):
        for changed in (False,True):
            with self.subTest(changed=changed), patch.object(managed40, 'selected', return_value=False):
                x = self.fixture(test_catalog57.Catalog)
                op = Operations(x.root/'ops', Fernet.generate_key())
                x.ctx.update(notify=op.notify)
                cfg = dict(problems68.DEFAULT, library='observe')
                op.put(problems68.CONFIG,cfg)
                x.enroll()
                def poll():
                    x.run_due()
                    rows = list(media69._series(x.root/'series22.sqlite'))
                    problems68.observe(op, 'library', rows, cfg)
                    return {c['id'] for c in overview70.status(op)['entries']}
                x.dest.failed = True
                first = poll()
                self.assertEqual(len(first),1)
                self.assertEqual(poll(),first)
                self.assertEqual(len(list(attention49.control(op))),1)
                x.dest.failed = False
                if changed:
                    x.dest.scope = 'other installation'
                    self.assertTrue(first <= poll())
                else:
                    self.assertFalse(poll())
                    self.assertFalse(poll())
                    self.assertEqual(problems68.read(op)['items'][next(iter(first))]['state'],'resolved')

    def test_12_twin_titles_remain_two_cases_not_four(self):
        x = self.fixture(test_sync70.TitleReceipts)
        op = Operations(x.root/'ops',Fernet.generate_key())
        with patch.dict(os.environ,ADMIN_STATE_DIR=str(x.root)),patch.object(managed40,'selected',return_value=False):
            rows = x.publish(dict(at='1',blocked=[dict(abs_id='1',title='Titel',reason='Konflikt')],
                                  ebooks=dict(blocked=[dict(file_id=3,title='Titel',reason='Konflikt')])))
            self.assertEqual(len(list(attention49.sync())),2)
            cfg = dict(problems68.DEFAULT,library='observe')
            op.put(problems68.CONFIG,cfg)
            problems68.observe(op,'library',list(rows.values()),cfg)
            with patch.object(attention49,'music',return_value=[]):
                items = [r for r in attention49.sources(None,dict(ops=op),False) if r['page'] in ('books','audiobooks')]
            self.assertEqual(len(items),2,items)
            self.assertEqual(len({r['case70'] for r in items}),2)
            self.assertEqual({r['page'] for r in items},{'audiobooks','books'})
            self.assertNotIn('ref71',str(items))

    def test_12_dav_one_active_case_direct_link_history_and_recovery(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        ops=Operations(root,Fernet.generate_key())
        self.enterContext(patch.object(managed40,'selected',return_value=False))
        self.enterContext(patch.object(server67,'endpoints',return_value=[]))
        self.enterContext(patch.object(server67,'status',return_value=dict(components=[],checks=[],backups=[],connected=True)))
        self.enterContext(patch.object(server67,'_monitoring'))
        self.enterContext(patch.object(server67,'_history',return_value=[]))
        ref = 'a'*20
        job=dict(id='test',ref=ref,action='preview')
        ops.put(dav26.CFG,dict(accounts={},pairs={ref:dict(id=ref,name='PRIVAT',schedule='off')},history=[]))
        def compare(counts):
            ops.put(dav26.JOB,job)
            dav26._finish(ops,job,('example',dict(counts=counts)))
        def scan():
            problems68.observe(ops,'server',server67.scan(ops,{},{}),problems68.policy(ops))
        compare(dict(conflict=1))
        previous,=attention49.control(ops)
        scan()
        item,=attention49.control(ops)
        self.assertEqual(item['case70'],previous['case70'])
        self.assertEqual((item['page'],item['group'],item['dav71']), ('cardcal26','critical',ref))
        self.assertNotIn('PRIVAT',str(item))
        compare({})
        self.assertFalse(list(attention49.control(ops)))
        scan()
        row = problems68.read(ops)['items'][item['case70']]
        self.assertEqual(row['state'],'resolved')
        self.assertEqual([x['level'] for x in row['item']['notices71']],['recovered','critical'])

    def test_14_host_overrides_stale_local_plan_without_leaking_names(self):
        n = self.fixture(test_night69.Night)
        s = self.fixture(test_69_ai.Scoped)
        n.db.notify.side_effect=Operations.notify.__get__(n.db)
        n.db.put('timeline',dict(at=n.now-72000, decisions={'PRIVAT':'done'}))
        with patch.object(managed40,'write'),patch.object(reports22,'deliver'):
            managed40.tick(n.ctx,n.cfg,dt.datetime.fromtimestamp(n.now,dt.timezone.utc))
        ctx=s.ctx=runtime22.context(n.db)
        model=s.profile("Beispiel",fields=['diagnosis','metadata'])
        task='maintenance.summary'
        s.task(model,task,fields=['diagnosis','metadata'],mode='hint')
        ui=overview70.status(n.db)
        preview=s.call('preview',task=task)['data']
        with ai22.database(ctx) as conn:
            ai22.save(conn,'mcp',dict(mcp22.DEFAULT,internal=True,allowed=['night_status']))
        mcp=mcp22.diagnostic('night_status',ctx)
        self.assertEqual(mcp['counts'],ui['counts'])
        self.assertTrue(mcp['current'] and mcp['host'])
        self.assertEqual(preview['context'],mcp['context'])
        self.assertIn('5 offene Wartungsaufgaben',preview['context'])
        self.assertNotIn('PRIVAT',str((preview,mcp)))
        self.assertNotIn('decisions',mcp)
        s.task(model,task,fields=['metadata'],mode='hint')
        limited=s.call('preview',task=task)
        self.assertTrue(limited['limited71'])
        self.assertNotIn('context',limited['data'])
        self.assertFalse(s.model.called)
