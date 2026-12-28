"""Synthetic Kopia/SABnzbd host observations. No Docker commands, server requests or real files."""
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import ntfy_apps35 as apps
import ntfy_host35 as host


NOW = 1770000000


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def backup(key="one", end=NOW-30, path="/test/private", hostname="fixture-host", **values):
    return dict(id=key, source=dict(host=hostname,userName="fixture-user",path=path),
                endTime=iso(end), startTime=iso(end-10), **values)


def slot(key="foo", status="Completed", category="media", **values):
    return dict(nzo_id=key, status=status,category=category,**values)


def transition(key, data, old=None, **options):
    previous = old or {}
    def local(request):
        assert request == {"op":"ntfy35","key":key,"since":previous.get("since",0)}
        return {"state":"ready","key":key,"stamp":data["stamp"],"data":data}
    return host.poll(local, key, options, previous)


class Kopia(unittest.TestCase):
    def observe(self, snapshots, old=None, now=NOW, cfg=None, **options):
        run = Mock(return_value=json.dumps(snapshots))
        data = apps.host_snapshot("kopia", cfg or {}, 0, now, run)
        cli, timeout = run.call_args.args
        self.assertEqual(cli[:5],["docker","exec","kopia","kopia","snapshot"])
        self.assertIn("--json",cli)
        self.assertNotIn("--storage-stats",cli)
        result = transition("kopia", data, old, **options)
        encoded = json.dumps([data,result])
        for private in ("/test/private", "fixture-user", "fixture-host", "private-reason"):
            self.assertNotIn(private,encoded)
        return result

    def test_baseline_age_recovery_and_success(self):
        old, notices, details = self.observe([backup()])
        self.assertFalse(notices)
        self.assertEqual(len(details["available"]),1)
        self.assertFalse(self.observe([backup()],old,NOW+3600*48-30)[1])
        stale, notices, _ = self.observe([backup()],old,NOW+3600*48)
        self.assertEqual([e["kind"] for e in notices], ["problem"])
        self.assertFalse(self.observe([backup()],stale,NOW+3600*49)[1])
        other = backup("two",NOW+3600*49)
        ok, notices, _ = self.observe([backup(),other],stale,NOW+3600*49)
        self.assertEqual([e["kind"] for e in notices], ["recovery"])
        third = backup("three",NOW+3600*49+10)
        state, notices, _ = self.observe([other,third,third],ok,NOW+3600*49+10)
        self.assertEqual([e["kind"] for e in notices], ["success"])
        self.assertFalse(self.observe([third,other],state,NOW+3600*49+20)[1])

    def test_failures_are_not_successful_snapshots(self):
        old = self.observe([backup()])[0]
        rows = [backup(),backup("a",stats=dict(errorCount=1)),backup("b",stats=dict(ignoredErrorCount=2)),
                backup("c",rootEntry=dict(summ=dict(numFailed=3))),backup("d",incompleteReason="private-reason"),
                backup("e",entry=dict(summ=dict(numFailed=4))),backup("f",incompleteReason="checkpoint")]
        state, events, _ = self.observe(rows,old)
        self.assertEqual(len(events),5)
        self.assertTrue(all(e["kind"]=="problem" and e["priority"]==4 for e in events))
        self.assertFalse(self.observe(rows,state)[1])
        self.assertEqual(len(self.observe(rows,state,NOW+4000,minimum=1)[1]),1)
        for limit in (0,721,True):
            with self.assertRaises(ValueError):
                self.observe(rows,state,minimum=limit)

    def test_missing_expected_and_retired_source(self):
        cfg = {"sources": {"/test/private":"Data","/test/other":"Server"}}
        old, events, info = self.observe([backup()],cfg=cfg)
        self.assertEqual(info["available"],["Data","Server"])
        self.assertEqual(len(events),1)
        self.assertIn("Server",events[0]["message"])
        retired = dict(cfg,retired=["/test/other"])
        state, events, _ = self.observe([backup()], old, cfg=retired)
        self.assertEqual([e["kind"] for e in events],["recovery"])
        self.assertFalse(self.observe([backup()],state,cfg=retired)[1])
        with self.assertRaises(ValueError):
            self.observe([backup(),backup("other",hostname="conflict")],cfg=cfg)
        self.assertEqual(len(self.observe([backup(),backup("other",hostname="second")])[2]["available"]),2)

    def test_empty_and_disappearing_inventory(self):
        empty, alerts, _ = self.observe([])
        self.assertEqual(len(alerts),1)
        self.assertFalse(self.observe([],empty)[1])
        old = self.observe([backup()])[0]
        missing, alerts, _ = self.observe([],old)
        self.assertEqual(len(alerts),1)
        self.assertEqual(alerts[0]["kind"],"problem")
        self.assertFalse(self.observe([],missing)[1])

    def test_explicit_retirement_file_and_matching_old_source(self):
        state, _, _ = self.observe([backup()])
        missing, _, _ = self.observe([],state)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work).resolve()/"retired.json"
            path.write_text(json.dumps(state["known"]))
            retired, events, details = self.observe([],missing,cfg={"retired_file":str(path)})
            self.assertFalse(retired["issues"])
            self.assertFalse(details["available"])
            self.assertEqual([e["kind"] for e in events],["recovery"])

    def test_exclusions_and_snapshot_limit(self):
        cfg = {"sources": {"/test/private": "Backup"}}
        old = self.observe([backup()],cfg=cfg)[0]
        self.assertFalse(self.observe([backup("new")],old,cfg=cfg,exclude=["Backup"])[1])
        many = [backup(str(i),NOW-i) for i in range(510)]
        state, notices, _ = self.observe(many,old,cfg=cfg)
        self.assertEqual(len(notices),20)
        self.assertFalse(self.observe(many[1:],state,cfg=cfg)[1])

    def test_parent_deferral_and_exact_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            cfg = dict(receipt_file=str(folder/"receipt.json"),running_file=str(folder/"running.json"),
                       summary_sources=["/test/private"])
            old = self.observe([backup()])[0]
            job = dict(started=iso(NOW-180),owner_pid=27,invocation_id="c"*32)
            (folder/"running.json").write_text(json.dumps(job))
            live = "ActiveState=active\nMainPID=27\nInvocationID=" + "c"*32
            rows = json.dumps([backup("reported"),backup("unreported")])
            data = apps.host_snapshot("kopia",cfg,NOW,NOW,Mock(side_effect=[live,rows]))
            pending, events, _ = transition("kopia",data,old)
            self.assertFalse(events)
            self.assertEqual(len(pending["pending"]),2)
            (folder/"receipt.json").write_text(json.dumps({"reported":{"enqueued_at":NOW}}))
            inactive = live.replace("MainPID=27","MainPID=28")
            done = apps.host_snapshot("kopia",cfg,NOW,NOW,Mock(side_effect=[inactive,rows]))
            new, events, _ = transition("kopia",done,pending)
            self.assertEqual([e["kind"] for e in events],["success"])
            self.assertFalse(transition("kopia",done,new)[1])

    def test_malformed_observation_and_host_permission(self):
        for raw in ([{"id":"private"}],[backup(end=NOW+1000)], [backup(stats=dict(errorCount=-1))]):
            with self.assertRaisesRegex(ValueError, "Freigabe"):
                apps.host_snapshot("kopia",{},0,NOW,Mock(return_value=json.dumps(raw)))
        probe = host.Observer({"ntfy35":{"enabled":[]}},run=Mock(side_effect=RuntimeError))
        self.assertEqual(probe.request({"key":"kopia","op":"ntfy35"})["state"],"disabled")
        probe.run.assert_not_called()


class SabNZBD(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.secret = "example-test-fixture-123456"
        self.path = Path(folder).resolve()/"fixture.key"
        self.path.write_text(self.secret+"\n")
        self.path.chmod(0o600)
        self.cfg = dict(api_key_file=str(self.path),url="http://127.0.0.1:8080/sabnzbd/api")
        self.client = self.enterContext(patch.object(apps.http.client,"HTTPConnection"))
        self.https = self.enterContext(patch.object(apps.http.client,"HTTPSConnection"))

    def observe(self, slots, old=None, cfg=None, run=None, status=200, **options):
        reply = self.client.return_value.getresponse.return_value.__enter__.return_value
        reply.status = status
        reply.read1.side_effect = BytesIO(json.dumps(dict(history=dict(slots=slots))).encode()).read
        data = apps.host_snapshot("sabnzbd",cfg or self.cfg,0,NOW,run)
        result = transition("sabnzbd",data,old,**options)
        response = json.dumps([data,result])
        self.assertNotIn(self.secret,response)
        self.assertNotIn(str(self.path),response)
        self.assertNotIn("private message",response)
        return result

    def test_history_transitions_and_minimal_request(self):
        rows = [slot("done"),slot("pending",status="Repairing")]
        state, events, info = self.observe(rows)
        self.assertFalse(events)
        self.assertEqual(info["available"],["media"])
        method, path = self.client.return_value.request.call_args.args
        self.assertEqual((method,path),("POST","/sabnzbd/api"))
        params = parse_qs(self.client.return_value.request.call_args.kwargs["body"])
        self.assertEqual(params,{"mode":["history"],"apikey":[self.secret],"start":["0"],"limit":["200"],"output":["json"]})
        updated = [slot("done"),slot("pending","Failed",name="private message",fail_message=self.secret),slot("extra")]
        next_state, events, _ = self.observe(updated,state)
        self.assertEqual([e["kind"] for e in events],["problem","success"])
        self.assertFalse(self.observe(updated,next_state)[1])
        self.assertFalse(self.observe([],next_state)[1])
        self.assertEqual(self.observe([slot("pending")],next_state)[1][0]["kind"],"recovery")

    def test_categories_and_opt_in_names(self):
        first = self.observe([])[0]
        rows = [slot(name="Allowed Name"),slot("other",category="other",name=self.secret)]
        notices = self.observe(rows,first,include=["media"],cfg=dict(self.cfg,include_names=True))[1]
        self.assertEqual(len(notices),1)
        self.assertIn("Allowed Name",notices[0]["message"])
        self.assertFalse(self.observe(rows,first,exclude=["media","other"])[1])
        self.assertEqual(self.observe(rows,first)[1][0]["id"],notices[0]["id"])

    def test_container_endpoint_requires_explicit_private_network(self):
        cfg = dict(api_key_file=str(self.path),container="sab",network="apps")
        run = Mock(return_value="apps 172.20.2.3\nexternal 172.24.0.3")
        self.observe([],cfg=cfg,run=run)
        self.client.assert_called_with("172.20.2.3",8080,timeout=8)
        self.assertNotIn("Mounts",str(run.call_args))
        self.assertNotIn("Env",str(run.call_args))
        for output in ("apps 1.1.1.1","apps 169.254.169.254","apps 172.20.0.1\napps 172.20.0.2",""):
            with self.assertRaises(ValueError):
                apps.host_snapshot("sabnzbd",cfg,0,NOW,Mock(return_value=output))

    def test_secret_permissions_and_loopback_enforced_before_transport(self):
        for url in ("http://example.org/api","https://127.0.0.1.example/api","http://user@localhost/api",
                    "http://127.0.0.1/api?key=secret","file:///tmp/api","http://[::1]/bad"):
            with self.assertRaises(ValueError):
                self.observe([],cfg=dict(self.cfg,url=url))
        link = self.path.with_name("link")
        link.symlink_to(self.path)
        with self.assertRaises(ValueError):
            self.observe([],cfg=dict(self.cfg,api_key_file=str(link)))
        self.path.chmod(0o640)
        with self.assertRaises(ValueError):
            self.observe([])
        self.client.assert_not_called()
        self.https.assert_not_called()

    def test_redirect_and_conflicting_records_fail_without_advancing(self):
        with self.assertRaises(ValueError):
            self.observe([],status=302)
        self.assertEqual(self.client.call_count,1)
        with self.assertRaises(ValueError):
            self.observe([slot("a"),slot("a","Failed")])
        with self.assertRaises(ValueError):
            self.observe([slot(str(i)) for i in range(201)])

