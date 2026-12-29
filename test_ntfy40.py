"""Offline transitions, fake local monitors and response fixtures. No remote calls."""
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch, mock_open

import images38
import ntfy35 as n
import ntfy_apps35 as apps
import ntfy_host35 as host
import ntfy_inputs35 as inputs
import test_ntfy_receipts38 as receipts
import test_ntfy_inputs35 as collectors
from test_ntfy_host35 import A, B, docker

NOW = collectors.NOW


class Observation(unittest.TestCase):
    def test_inventory_retry_and_unstable_rejected(self):
        run=Mock(side_effect=[A, B, B, B])
        ob=host.Observer({"ntfy35":{"confirm_inventory":True}},run=run)
        with patch.object(ob,"_inspect", side_effect=[{"old":docker()},{"new":docker(ident=B)}]):
            self.assertEqual(list(ob._stable_docker()), ["new"])
        run.side_effect=[A,B,A,B]
        with patch.object(ob,"_inspect",return_value={}), self.assertRaises(ValueError):
            ob._stable_docker()
        run.side_effect=[A,B,B,B]
        with patch.object(ob,"_inspect",side_effect=[ValueError(),{"new":docker(ident=B)}]):
            self.assertEqual(list(ob._stable_docker()), ["new"])

    def test_rapid_recovery_and_gap_despite_clean_exits(self):
        prefix=f"{(NOW-1)*10**9}\t{A}\tserver\t"
        lines=[prefix+"die\t0"]*255 + [prefix+"health_status: unhealthy\t"]
        ob=host.Observer({"ntfy35":{}},run=Mock(return_value="\n".join(lines)))
        events,gap=ob._events(NOW-60,NOW)
        self.assertTrue(gap)
        self.assertEqual(len(events),1)
        sample=dict(rows={"server":docker()},services={},errors=[],pending=False,gap=False,events=[],verified=True)
        scan=host.Scan("docker",{}, {}, NOW-60)
        scan.docker(sample)
        current=host.Scan("docker",{},scan.new,NOW)
        current.docker(dict(sample,events=events))
        self.assertEqual(current.new["verified_at"],NOW)
        self.assertEqual(len(current.events),1)
        self.assertIn("zwischen zwei Prüfungen",current.events[0]["message"])
        maintenance=host.Scan("docker",{},scan.new,NOW)
        maintenance.docker(dict(sample,events=events,rows={"server":docker(planned=True)}))
        self.assertFalse(maintenance.events)

    def test_systemd_retains_failed_state_until_actual_recovery(self):
        name="demo.service"
        old={}
        for i,(state,count,saved) in enumerate((("running",0,"running"),("failed",1,"failed"),
                ("idle",0,"stopped"),("starting",0,"stopped"),("running",1,"running"))):
            check=host.Scan("systemd",{},old,NOW+i)
            check.systemd(dict(units={name:state},verified=True))
            self.assertEqual(check.new["units"][name],saved)
            self.assertEqual(check.new["failed"],[name] if state=="failed" else [])
            self.assertEqual(check.new["verified_at"],NOW+i)
            self.assertEqual(len(check.events),count)
            old=check.new
        self.assertEqual(check.events[0]["kind"],"recovery")

    def test_unit_crosscheck_includes_non_services_and_retries_drift(self):
        row=dict(unit="sample.mount",active="failed",sub="failed")
        blob=json.dumps([row])
        call=Mock(side_effect=[blob,"[]",blob,blob])
        ob=host.Observer({"ntfy35":{"confirm_inventory":True}},run=call)
        result=ob.systemd(0,NOW)
        self.assertTrue(result["verified"])
        self.assertEqual(result["units"],{"sample.mount":"failed"})
        call.side_effect=[blob,"[]",blob,"[]"]
        with self.assertRaises(ValueError):
            ob.systemd(0,NOW)

    def test_storage_errors_do_not_block_other_mounts_or_kernel_evidence(self):
        ob=host.Observer({"ntfy35":{"mounts":{"invalid":{},"sample":{"path":"/tmp/test","fstype":"ext4"}}}})
        record="22 11 8:16 / /tmp/test rw,relatime - ext4 /dev/example ro\n"
        with patch.object(Path,"open",mock_open(read_data=record)):
            data=ob.storage(NOW,NOW)
        self.assertEqual(data["mounts"],{"invalid":"unknown","sample":"mode"})
        scan=host.Scan("storage",{}, {},NOW)
        scan.storage(dict(data,critical=1,usb=2))
        self.assertEqual(scan.new["last_critical_io_at"],NOW)
        self.assertEqual(scan.new["last_usb_warning_at"],NOW)
        self.assertEqual(len(scan.events),3)

    def test_disk_boundary_and_recovery(self):
        s=host.Scan("disk",{}, {},NOW)
        s.disk(dict(total=100,free=4),dict(minimum=5))
        self.assertEqual(s.events[0]["priority"],5)
        self.assertEqual(s.new["free"],4)
        recovered=host.Scan("disk",{},s.new,NOW+1)
        recovered.disk(dict(total=100,free=5),dict(minimum=5))
        self.assertEqual(recovered.events[0]["kind"],"recovery")

    def test_reboot_even_when_unable_to_get_packages(self):
        ob=host.Observer({"ntfy35":{}},run=Mock(side_effect=OSError()))
        with patch.object(Path,"exists",return_value=True):
            result=ob.debian(0,NOW)
        scan=host.Scan("debian",{},{"versions":{"example":"2.2"}},NOW)
        scan.updates(result)
        self.assertTrue(scan.details["partial"])
        self.assertEqual(scan.new["versions"],{"example":"2.2"})
        self.assertEqual(len(scan.events),1)


class BackupsAndJobs(unittest.TestCase):
    def test_confirmed_retirement_after_archive_disappears_keeps_other_old_sources(self):
        rows=[collectors.snapshot("base","/central"),collectors.snapshot("old","/old"),
              collectors.snapshot("older","/older")]
        cfg=dict(sources={"/central":"Central"},discover_extra=True,protected_summary=True)
        def capture(data,old,retired=()):
            with patch.object(inputs,"kopia_meta",return_value=(set(retired),{},{})):
                snapshot=apps.host_snapshot("kopia",cfg,0,NOW,Mock(return_value=json.dumps(data)))
            return apps.poll("kopia",{},old,snapshot)
        start,_,info=capture(rows,{})
        self.assertEqual(len(info["backups"]),3)
        self.assertEqual(start["expected"],["Central"])
        absent,events,_=capture(rows[:1],start)
        self.assertEqual(len(events),2)
        final,notices,info=capture(rows[:1],absent,[inputs.digest("/old")])
        self.assertEqual(len(final["issues"]),1)
        self.assertEqual([x["kind"] for x in notices],["recovery"])
        self.assertEqual(len(info["backups"]),2)
        self.assertNotIn("/old",json.dumps([final,notices,info]))
        self.assertFalse(capture(rows[:1],final,[inputs.digest("/old")])[1])

    def test_explicit_sab_details_redact_paths_passwords_urls_and_keep_error_context(self):
        fake=collectors.SabContainer()
        fake.setUp()
        self.addCleanup(fake.doCleanups)
        job=dict(fake.job,category="mus",name="Werk – Edition 4 (2025)",
                 fail_message="Beschädigt /private/data/foo.zip https://invalid.example/file")
        jobs=[job,dict(job,nzo_id="second",fail_message="Token: example-token"),
              dict(job,nzo_id="third",name=fake.secret,fail_message="Login xyz@example.org")]
        with patch.object(inputs,"SAB_HISTORY",inputs.SAB_DETAILS):
            wire=fake.simulate(jobs)
        run=Mock(return_value=wire)
        data=apps.host_snapshot("sabnzbd",dict(fake.cfg,include_details=True),0,NOW,run)
        self.assertEqual(run.call_args.args[0][-1],inputs.SAB_DETAILS)
        old=apps.poll("sabnzbd",{}, {},dict(stamp=NOW,rows=[],limited=False))[0]
        state,messages,_=apps.poll("sabnzbd",{},old,data)
        self.assertEqual(len(messages),3)
        self.assertIn("Werk – Edition",messages[0]["message"])
        self.assertIn("Beschädigt",messages[0]["message"])
        self.assertNotIn("Edition",json.dumps(state))
        for secret in (fake.secret,"example-token","xyz@example.org","invalid.example","foo.zip","/private"):
            self.assertNotIn(secret,wire+json.dumps(messages))
        self.assertFalse(apps.poll("sabnzbd",{},state,data)[1])

    def test_sab_notify_history_gap_once(self):
        rows=[dict(status="Completed",end=NOW,category="mus",id=f"{i:032x}",name="") for i in range(200)]
        data=dict(rows=rows,stamp=NOW,limited=True)
        first=apps.poll("sabnzbd",{}, {},data)[0]
        later=dict(data,rows=[dict(row,id=f"{i+200:032x}") for i,row in enumerate(rows)])
        state,events,_=apps.poll("sabnzbd",{},first,later)
        self.assertTrue(state["gap"])
        self.assertIn("Überschneidung",events[0]["message"])
        self.assertFalse(apps.poll("sabnzbd",{},state,later)[1])


class Delivery(unittest.TestCase):
    def setUp(self):
        self.ctx=receipts.Receipts()
        self.ctx.setUp()
        self.addCleanup(self.ctx.doCleanups)

    def test_write_only_skips_get_and_blocks_even_explicit_test(self):
        f=self.ctx
        f.cfg["verify_cache"]=True
        f.cat["write_only"]=True
        f.enqueue()
        n._deliver(f.ops,f.now)
        self.assertEqual(f.http.call_count,1)
        self.assertEqual(f.http.call_args.args[0],"POST")
        with self.assertRaises(ValueError):
            f.action("test",id=f.cat["id"],verify_cache=True,one_shot=True)
        self.assertEqual(f.http.call_count,1)
        self.assertTrue(f.action("state")["config"]["categories"][1]["write_only"])

    def test_drydock_exact_receipt_and_fallback(self):
        image={"registry":{"url":"https://registry-1.docker.io"},"name":"library/example","digest":{"watch":True}}
        status={"tag":"1.0","digest":"sha256:"+"c"*64}
        change={"kind":"digest","remoteValue":status["digest"]}
        stamp=inputs.digest(json.dumps(dict(**status,created=None,**change),separators=(",",":")))
        row=("sample",json.dumps(image),"1.0",None,1,json.dumps(status),json.dumps(change),stamp,NOW)
        def rt(*rows):
            return {"drydock":dict(at=NOW,state="ready",receipts=inputs.drydock_projection(rows,NOW-90,NOW))}
        claim=images38.receipt_target("docker.io/library/example","1.0","digest",status["digest"],["sample"])
        self.assertEqual(n._image_delivery(rt(row),claim,NOW),"covered")
        self.assertEqual(n._image_delivery(rt(row),claim,NOW+181),"direct")
        self.assertEqual(n._image_delivery(rt(row[:-1]+(NOW-100,)),claim,NOW),"wait")
        self.assertEqual(n._image_delivery(rt(row[:-2]+("f"*64,NOW)),claim,NOW),"wait")
        self.assertEqual(n._image_delivery(rt(row),dict(claim,members=["sample","missing"]),NOW),"direct")
        self.assertEqual(n._image_delivery(rt(row),dict(claim,key="a"*64),NOW),"direct")
        self.assertEqual(n._image_delivery(dict(drydock={"state":"unavailable"}),claim,NOW),"direct")

    def test_due_date_rechecks_delivery_before_fallback(self):
        f=self.ctx
        f.cfg["watches"][0]["category"]="server-updates"
        f.action("save",config=f.cfg)
        claim={"members":["sample"],"key":"a"*64}
        marker={"sample":[claim["key"],False]}
        cfg=n.load(f.ops)[0]
        with f.ops.transaction() as con:
            rt=n.runtime(f.ops,con)
            rt["drydock"]=dict(at=f.now,state="ready",receipts=marker)
            n._record(rt,cfg,cfg["watches"][0],
                [dict(id="new",kind="update",title="title",message="test",priority=3,drydock=claim)],f.now,False)
            due=rt["queue"][0]["next"]
            f.ops.put(n.RUNTIME,rt,con)
        self.assertGreater(due,f.now)
        self.assertIsNone(n._claim(f.ops,due-1)[1])
        with f.ops.transaction() as con:
            rt=n.runtime(f.ops,con)
            rt["drydock"]["receipts"]["sample"][1]=True
            rt["drydock"]["at"]=due
            f.ops.put(n.RUNTIME,rt,con)
        self.assertIsNone(n._claim(f.ops,due)[1])
        self.assertEqual(n.runtime(f.ops)["history"][0]["state"],"covered")
        self.assertFalse(n.runtime(f.ops)["queue"])
        f.http.assert_not_called()
