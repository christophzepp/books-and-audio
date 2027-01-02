"""Production request handlers with isolated stores and simulated upstreams."""
import io
import os
import unittest
from email.message import Message
from types import SimpleNamespace
from unittest.mock import patch, Mock

import booksources30 as books
import dav26
import gpodder_relay
import lidarr29
import links71
import livetv26
import services71
import service_checks72 as checks
import test_booksources30
import test_lidarr29
import test_livetv26
import test_tracking26
import tracking26
from lidarr29_engine import indexer
from tracking_source import NativeTrackingSource


class Handovers(unittest.TestCase):
    def fixture(self, cls):
        obj = cls()
        self.addCleanup(obj.doCleanups)
        obj.setUp()
        return obj

    def request(self, server, path, key):
        obj = SimpleNamespace(server=server, command="GET", path=path, headers=Message(),
                              wfile=io.BytesIO(), send_response=Mock(), send_header=Mock(), end_headers=Mock())
        obj.headers["X-Api-Key"] = key
        return obj

    def active(self, ops):
        return {key:row["page71"] for key,row in links71.incident_rows(ops,current=True)}

    def test_08_floppy_outage_and_real_recovery(self):
        t = self.fixture(test_tracking26.TrackingWorker)
        policy = t.enable()
        def probe():
            cls = listener.call_args.args[1]
            req = cls.__new__(cls)
            req.path = "/api/2/episodes/private-user.json"
            req.command = "GET"
            req.headers = {"User-Agent":"Floppy/1.2","Authorization":"injected"}
            req.respond = Mock()
            req.do_GET()
            return req.respond.call_args.args[0]
        def run():
            self.assertEqual([probe() for _ in range(4)], [503]*4)
            self.assertTrue(t.call()['running'])
            self.assertEqual(t.call()['fetch72']['failures'],4)
            self.assertEqual(self.active(t.ops)[checks.TRACK],'deliveries')
            source.side_effect = None
            source.return_value = test_tracking26.NativeSource([test_tracking26.native("2:3:4")]).capture("injected")
            self.assertEqual(probe(),200)
            self.assertNotIn(checks.TRACK,self.active(t.ops))
            self.assertEqual(t.call()['fetch72']['failures'],0)
            t.call('disable',confirm=True)
        with patch.object(tracking26,'Listener') as listener, patch.object(gpodder_relay.Relay,'authenticate'), \
                patch.object(NativeTrackingSource,'capture',side_effect=TimeoutError()) as source:
            listener.return_value.handle_request.side_effect=run
            tracking26._serve(t.ops,policy)

    def test_09_book_failures_bound_to_live_client(self):
        x=self.fixture(test_booksources30.BookSources)
        self.enterContext(patch.dict(os.environ,BA_BOOK30_LIVE="1"))
        x.save("prowlarr","P"*32)
        x.ops.put(books.BEAT,dict(pid=44,at=x.ops.clock(),ok=True))
        req=self.request(SimpleNamespace(ops=x.ops,gate=None),"/prowlarr/api?t=search&q=Beispiel&cat=3030","P"*32)
        x.lookup.side_effect=books.RateLimit(45)
        for _ in range(3):
            books.Handler.serve_api(req)
            req.send_response.assert_called_with(429)
        state=books.state(x.ops)
        self.assertTrue(state['healthy72'])
        self.assertTrue(state['search72']['prowlarr']['alarm'])
        self.assertEqual(self.active(x.ops)[checks.BOOK+'prowlarr'],'books')
        req.path='/prowlarr/api?t=caps'
        books.Handler.serve_api(req)
        self.assertIn(checks.BOOK+'prowlarr',self.active(x.ops))
        req.path='/prowlarr/api?t=search&q=Beispiel&cat=3030'
        x.lookup.side_effect=None
        books.Handler.serve_api(req)
        req.send_response.assert_called_with(200)
        self.assertFalse(self.active(x.ops))
        x.ops.put(books.BEAT,dict(pid=44,at=x.ops.clock()-100,ok=True))
        self.assertFalse(books.state(x.ops)['healthy72'])

    def test_10_live_indexer_separates_comparison_and_search(self):
        x=self.fixture(test_lidarr29.Profile)
        x.config["interval"]=300
        x.save()
        p=x.ops.get(lidarr29.PROFILE)
        lidarr29.compare(x.ops,p,lambda *_:dict(state="match",checks=[dict(passed=True)]*7))
        self.enterContext(patch.dict(os.environ,BA_LIDARR29_LIVE="1",BA_LIDARR29_APPROVAL=lidarr29.permit(x.ops)))
        with patch.object(lidarr29,'Operations',return_value=x.ops), patch.object(lidarr29,'binding'), \
                patch.object(lidarr29.threading.Thread,'start'),patch.object(indexer,'serve') as serve:
            lidarr29.worker('indexer',p['revision'],os.getpid())
        cb=serve.call_args.args[0]['observe72']
        run=Mock(return_value=b'<rss/>')
        server=SimpleNamespace(search=SimpleNamespace(run=run),access_key=b'testonly',shadow=False,observe72=cb)
        req=self.request(server,'/api?t=music&artist=Example&album=Demo','testonly')
        for err,code in [(indexer.Problem(429,'rate',45),429),(OSError(),503)]:
            run.side_effect=err
            for _ in range(3):
                indexer.Handler.dispatch(req)
                req.send_response.assert_called_with(code)
            state=lidarr29.state(x.ops)
            self.assertEqual(state["comparison"]["state"],"match")
            self.assertEqual(state['search72']['code'],code)
            self.assertTrue(state['search72']['alarm'])
            self.assertEqual(self.active(x.ops)[checks.MUSIC],"music22")
        checks.record(x.ops,checks.MUSIC,p['revision']-1,10**11,200)
        self.assertIn(checks.MUSIC,self.active(x.ops))
        run.side_effect=None
        ping=self.request(server,"/api?t=search","testonly")
        indexer.Handler.dispatch(ping)
        self.assertIn(checks.MUSIC,self.active(x.ops))
        indexer.Handler.dispatch(req)
        self.assertFalse(self.active(x.ops))

    def test_11_dav_removal_without_spurious_all_clear(self):
        x=self.fixture(test_livetv26.Offline)
        o=x.ops
        ref='b'*20
        self.enterContext(patch.dict(os.environ,BA_DAV26='1'))
        job=dict(id='test',ref=ref,action='preview')
        o.put(dav26.CFG,dict(accounts={},pairs={ref:dict(id=ref,name='DAV',schedule='off')},history=[],last=None))
        o.put(dav26.JOB,job)
        dav26._finish(o,job,('example',dict(counts=dict(conflict=1))))
        key='dav26.'+ref+'.drift'
        self.assertIn(key,self.active(o))
        dav26.handle('remove',dict(id=ref,type='pairs',confirm=True),o)
        self.assertFalse(self.active(o))
        with o.transaction(False) as con:
            self.assertEqual([r[0] for r in con.execute("SELECT level FROM notices WHERE k=?",(key,))],['critical'])
        o.notify(key,"old","critical")
        dav26._recover(o)
        self.assertFalse(self.active(o))

    def test_12_livetv_recheck_and_removed_channel(self):
        tv=self.fixture(test_livetv26.Offline)
        form=tv.form()
        tv.post("apply",**form)
        observe=services71.StreamChecks(tv.ops,revision=1)
        for _ in range(3):
            observe('test-1',False)
        self.assertIn(services71.STREAMS,self.active(tv.ops))
        with patch.object(livetv26,'fetch_master',return_value=livetv26.select_master(test_livetv26.MASTER,test_livetv26.URL)):
            self.assertTrue(tv.post('check',revision=1,slug='test-1')['matches'])
        self.assertFalse(self.active(tv.ops))
        for _ in range(3):
            observe('test-1',False)
        form.pop('ticket')
        form.update(revision=1,selected=['test-2'])
        tv.post('configure',**form)
        for _ in range(3):
            observe('test-1',False)
        self.assertEqual(tv.post('status')['streamFailures71'],0)
        self.assertFalse(self.active(tv.ops))
        self.assertFalse(tv.ops.get(services71.STREAM_STATUS))
