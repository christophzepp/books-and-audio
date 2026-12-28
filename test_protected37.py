"""Trust boundary, exact host comparisons and confirmed changes to an isolated schedule."""
from copy import deepcopy
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import maintenance22 as m
import media_plan36 as media
import night36
import night_host36 as probe
import protection36
from operations22 import Operations, digest


NOW = dt.datetime(2026, 12, 28, 16, 40, tzinfo=night36.BERLIN)
STAMP = int(NOW.timestamp())
GIB = 2 ** 30
SAMPLE = {
    "tdarr": dict(enabled=False, max_files=2, max_source_bytes=40*GIB,
                  cache_limit_bytes=110*GIB, free_reserve_bytes=280*GIB,
                  minimum_age_seconds=48*3600, minimum_saving_ratio=.29),
    "maintenance": dict(enabled=False, weekly_scrub_day=0),
    "guard": dict(sync_enabled=False),
}
EXPECTED = {
    "maintenance.enabled": False, "maintenance.weekly_scrub_day": 0,
    "guard.sync_enabled": False, "tdarr.enabled": False,
    "tdarr.max_files": 2, "tdarr.max_source_bytes": 40,
    "tdarr.cache_limit_bytes": 110, "tdarr.free_reserve_bytes": 280,
    "tdarr.minimum_age_seconds": 48, "tdarr.minimum_saving_ratio": 29,
}
LOG = dict(status="blocked", started="2026-12-27T21:00:01Z", finished="2026-12-28T01:05:06Z",
           phases=[dict(name="readarr_files", status="blocked", reason="missing_completion_marker",
                        may_be_running=False, receipt={"access_key": "RAW_SECRET"})])


def snapshot(summary=None):
    """Emulate both the privileged reader and the unprivileged observer without actual host files."""
    def read(path):
        if path.endswith("/runner.py"):
            return b"PHASES=[('readarr_files','folder_scan','readarr',30,False)]"
        if summary is not None:
            if path == probe.SUMMARY:
                return summary if type(summary) is bytes else json.dumps(summary).encode()
            raise PermissionError()
        if path.endswith("/active.json"):
            return json.dumps(LOG).encode()
        for key,(location,_) in probe.SOURCES.items():
            if path == location:
                return json.dumps(dict(SAMPLE[key],api_key="RAW_SECRET")).encode()
        raise FileNotFoundError()
    with patch.object(probe.time,"time",return_value=STAMP):
        return probe.snapshot(read,lambda: ({}, {}))


class ProtectedReport(unittest.TestCase):
    def test_direct_and_collector_agree_without_private_fields(self):
        direct = snapshot()
        self.assertEqual(direct["settings"], SAMPLE)
        self.assertEqual(direct["settings_source"], "direct")
        self.assertEqual(direct["blocked"], dict(id="readarr_files", inflight=False))
        self.assertEqual(direct["last"], dict(status="blocked", phase="readarr_files", inflight=False,
                         reason="missing_completion_marker", started=LOG["started"], finished=LOG["finished"]))
        observed = deepcopy(SAMPLE)
        observed["tdarr"]["url"] = "RAW_SECRET"
        observed["unrelated"] = {"user": "RAW_SECRET"}
        collector = snapshot(dict(version=1, timestamp=STAMP-60, settings=observed,
                                  last=dict(direct["last"], message="RAW_SECRET")))
        self.assertEqual(collector["settings_source"], "collector")
        self.assertEqual(collector["settings_at"], STAMP-60)
        self.assertEqual(collector["timestamp"], STAMP)
        for key in ("settings","blocked","last"):
            self.assertEqual(direct[key], collector[key])
        self.assertNotIn("RAW_SECRET", json.dumps([direct, collector]))

    def test_invalid_collector_sample_does_not_make_measurements_current(self):
        fresh = dict(version=1, timestamp=STAMP, settings=SAMPLE, last=dict(status="running"))
        duplicate = b'{"version":1,' + json.dumps(fresh).encode()[1:]
        for item in (dict(fresh,timestamp=STAMP-61), dict(fresh,timestamp=STAMP+1),
                     dict(fresh,version=2), dict(fresh,version=True), dict(fresh,timestamp=str(STAMP)),
                     dict(fresh,settings=[]), duplicate, b"{", b"[]"):
            with self.subTest(sample=item):
                doc = snapshot(item)
                self.assertEqual(doc["settings"], {})
                self.assertNotIn("settings_at", doc)
                self.assertNotIn("last", doc)

    def test_untrusted_files_and_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/"snapshot"
            f.write_bytes(b"{}")
            f.chmod(0o666)
            with self.assertRaises(ValueError):
                probe.read_fixed(f)
            link=f.with_suffix(".link")
            link.symlink_to(f)
            with self.assertRaises(OSError):
                probe.read_fixed(link)
            if os.getuid()!=0:
                f.chmod(0o600)
                with self.assertRaises(ValueError):
                    probe.read_fixed(f)

    def test_tail_and_earlier_open_work_are_not_masked_by_last_media_phase(self):
        row = dict(name="readarr_files",status="completed",may_be_running=False)
        log = dict(LOG, phases=[row], neutarr={"tail":dict(status="blocked",reason="lease_closed",open_jobs=[1])})
        last = probe.summarize_run(log)
        self.assertEqual((last["phase"],last["reason"],last["inflight"]), ("neutarr_tail","lease_closed",True))
        self.assertTrue(probe.summarize_run(dict(LOG, phases=[{},row]))["inflight"])
        self.assertTrue(probe.public_last(dict(last,status="blocked_inflight",inflight=False))["inflight"])
        self.assertIsNone(probe.public_last({"status":"unrecognized"}))
        filtered=probe.public_last(dict(last,phase="../../RAW_SECRET",reason="token=RAW_SECRET",started="RAW_SECRET"))
        self.assertNotIn("RAW_SECRET", json.dumps(filtered))

    def test_collector_writes_atomic_restricted_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            directory.chmod(0o750)
            target=directory/"summary.json"
            sample=dict(version=1, timestamp=STAMP, settings=deepcopy(SAMPLE))
            with patch.object(probe,"SUMMARY",str(target)), patch.object(probe,"protected_sample",return_value=sample), \
                 patch.object(probe.os,"geteuid",return_value=0), patch.object(probe.os,"lstat") as lstat:
                # Model the collector's root-owned runtime directory without requiring elevated tests.
                lstat.return_value=SimpleNamespace(st_mode=directory.stat().st_mode,st_uid=0,st_gid=os.getegid())
                probe.collect()
                self.assertEqual(json.loads(target.read_bytes()),sample)
                self.assertEqual(target.stat().st_mode & 0o777, 0o640)
                self.assertEqual(list(directory.iterdir()), [target])
                del sample["settings"]["guard"]
                with self.assertRaises(ValueError):
                    probe.collect()
                self.assertNotIn("guard",json.loads(target.read_bytes())["settings"])
                with patch.object(probe.os,"geteuid",return_value=1234), self.assertRaises(PermissionError):
                    probe.collect()


class ProtectedAdoption(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ops=Operations(Path(directory.name), Fernet.generate_key(), lambda: STAMP)
        self.plan=m.validate(dict(m.DEFAULTS, **media.preset(), paused=True, interval=37,
                                  protection36=dict(backup_time="01:00", retry_limit=6)))
        self.ops.put("schedule", self.plan)
        self.ops.put("owner", "existing-owner")
        self.evidence=snapshot()
        self.approved={t["id"]:digest(m.template(t)) for t in self.plan["tasks"]}
        self.calls=[]
        self.host_enabled=True

    def host(self,req):
        self.calls.append(req["op"])
        if req=={"op":"status"}:
            return dict(timestamp=STAMP, night36=self.host_enabled, approved_tasks=self.approved,
                        media36_tasks=list(self.approved), timer_active=True)
        if req=={"op":"night36"}:
            return self.evidence
        self.fail("Unexpected host call")

    def call(self,action,**kw):
        base=self.ops.get("schedule")
        return m.handle(action,{"revision":digest(base),**kw},dict(ops=self.ops,host=self.host))

    def preview(self):
        return self.call("status")["night36"]["protected37"]

    def test_only_confirmed_parameters_change_and_restoration_preserves_grants(self):
        preview=self.preview()
        self.assertEqual(preview["last"]["reason"],"missing_completion_marker")
        self.assertEqual(preview["changes"],10)
        self.assertRegex(preview["fingerprint"],r"^[a-f0-9]{64}$")
        self.assertEqual({row["id"]:row["actual"] for row in preview["rows"]},EXPECTED)
        self.assertTrue(all(row["state"]=="different" for row in preview["rows"]))
        self.assertEqual(self.ops.get("schedule"),self.plan)
        self.call("protected37",confirm=True,fingerprint=preview["fingerprint"])
        self.assertEqual(self.calls,["status","night36","status","night36"])
        expected=deepcopy(self.plan)
        expected["protection36"].update(weekly_scrub_day=0,expect_storage_enabled=False,
                                        expect_sync_enabled=False,expect_tdarr_enabled=False)
        video=next(t for t in expected["tasks"] if t["id"]=="tdarr_video")
        self.assertTrue(video["enabled"])
        video["params"].update(max_files=2,max_source_gib=40,min_age_hours=48,min_saving_percent=29,
                               cache_limit_gib=110,min_free_gib=280)
        self.assertEqual(self.ops.get("schedule"),expected)
        self.assertEqual(self.ops.get("previous"),self.plan)
        self.assertEqual(self.ops.get("owner"),"existing-owner")
        status=self.call("status")
        self.assertNotEqual(status["fingerprints"]["tdarr_video"], self.approved["tdarr_video"])
        self.assertEqual(status["runs"],[])
        self.assertEqual(status["night36"]["protected37"]["changes"],0)
        self.assertIsNone(status["night36"]["protected37"]["fingerprint"])
        self.assertTrue(any("Hostfreigabe" in text for text in status["night36"]["gaps"]))
        self.call("restore")
        self.assertEqual(self.ops.get("schedule"),self.plan)
        self.assertEqual(self.ops.get("owner"),"existing-owner")

    def test_wrong_payload_and_an_open_run_cannot_replace_the_draft(self):
        token=self.preview()["fingerprint"]
        payload=dict(confirm=True,fingerprint=token)
        for bad in ({},dict(payload,confirm=1),dict(payload,revision="old"),
                    dict(payload,fingerprint="old"),dict(payload,settings=SAMPLE)):
            with self.subTest(fields=bad), self.assertRaises(ValueError):
                self.call("protected37",**bad)
        self.host_enabled=False
        with self.assertRaises(ValueError):
            self.call("protected37",**payload)
        self.host_enabled=True
        with self.ops.transaction() as con:
            con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?)",("x","2020-12-01","lost","unknown",1,"","pending"))
        with self.assertRaises(ValueError):
            self.call("protected37",**payload)
        self.assertIsNone(self.ops.get("previous"))
        self.assertEqual(self.ops.get("schedule"),self.plan)

    def test_resample_before_adoption_checks_both_clocks_source_and_values(self):
        doc=self.evidence
        token=self.preview()["fingerprint"]
        changed=deepcopy(doc)
        changed["settings"]["tdarr"]["max_files"]=1
        for obs in (changed,dict(doc, timestamp=STAMP-61),dict(doc, settings_at=STAMP-61),
                    dict(doc, settings_at=STAMP+1),dict(doc, timestamp=STAMP+1),
                    dict(doc, settings_source="collector"),dict(doc, settings_source="invalid"),{}):
            with self.subTest(source=obs.get("settings_source"),time=obs.get("settings_at")),self.assertRaises(ValueError):
                self.evidence=obs
                self.call("protected37",confirm=True,fingerprint=token)
        self.assertIsNone(self.ops.get("previous"))
        self.assertEqual(self.ops.get("schedule"),self.plan)
        self.evidence=snapshot(dict(version=1,timestamp=STAMP-20,settings=SAMPLE))
        token=self.preview()["fingerprint"]
        self.evidence["settings_at"]+=10
        self.call("protected37",confirm=True,fingerprint=token)
        self.assertEqual(self.preview()["changes"],0)

    def test_legacy_readout_is_visible_but_cannot_be_adopted_without_provenance(self):
        for key in ("settings_at","settings_source"):
            doc=dict(self.evidence)
            del doc[key]
            view,updated=night36._project(self.plan,doc,NOW)
            self.assertEqual({r["id"]:r["actual"] for r in view["rows"]},EXPECTED)
            self.assertIsNone(view["fingerprint"])
            self.assertIsNone(updated)
        doc=dict(self.evidence, settings_source="collector")
        del doc["settings_at"]
        for obs in (doc,dict(self.evidence,version=True)):
            view,updated=night36._project(self.plan,obs,NOW)
            self.assertTrue(all(r["state"]=="unavailable" for r in view["rows"]))
            self.assertIsNone(updated)

    def test_no_rounding_type_confusion_or_unapproved_limits(self):
        for section,key,value in (
            ("tdarr","max_source_bytes",50*GIB-1),("tdarr","cache_limit_bytes",150*GIB-1),
            ("tdarr","free_reserve_bytes",200*GIB+1),("tdarr","minimum_saving_ratio",.15000000001),
            ("tdarr","minimum_age_seconds",86401),("tdarr","minimum_saving_ratio",float("nan")),
            ("tdarr","max_files",True),("tdarr","max_files",4),("maintenance","weekly_scrub_day",7),
            ("maintenance","enabled",1),("tdarr","enabled","true"),("guard","sync_enabled",None)):
            with self.subTest(field=key,value=value):
                doc=deepcopy(self.evidence)
                doc["settings"][section][key]=value
                preview,updated=night36._project(self.plan,doc,NOW)
                self.assertIsNone(preview["fingerprint"])
                self.assertTrue(preview["reason"])
                self.assertIsNone(updated)
                row=next(row for row in preview["rows"] if row["id"]==section+"."+key)
                self.assertNotEqual(row["state"],"match")

    def test_no_protected_import_for_foreign_absent_or_active_task(self):
        foreign=m.task_definition(dict(id="tdarr_video",kind="program",target="other",action="run"))
        for plan in (dict(self.plan,tasks=[]),dict(self.plan,tasks=[foreign]),dict(self.plan,mode="active")):
            with self.subTest(mode=plan["mode"]):
                self.ops.put("schedule",plan)
                self.assertIsNone(self.preview()["fingerprint"])
                with self.assertRaises(ValueError):
                    self.call("protected37",confirm=True,fingerprint="test")
                self.assertEqual(self.ops.get("schedule"),plan)

    def test_native_constraints_still_apply_to_read_only_observer(self):
        self.approved={}
        changed=deepcopy(next(t for t in self.plan["tasks"] if t["id"]=="tdarr_video"))
        changed["params"]["min_free_gib"]=199
        with self.assertRaises(ValueError):
            self.call("upsert",task=changed)
        self.assertEqual(self.ops.get("schedule"),self.plan)

    def test_preexisting_active_plan_keeps_its_signature_during_pause(self):
        old=dict(self.plan,mode="active",paused=False)
        self.assertTrue(set(old["protection36"]).isdisjoint(protection36.SWITCHES))
        self.ops.put("schedule",old)
        self.call("pause")
        self.assertEqual(self.ops.get("schedule"),dict(old,paused=True))
        status=self.call("status")
        self.assertEqual(status["plan"],m.signature(old))
        self.assertTrue(all(status["night36"]["protection"][k] is True for k in protection36.SWITCHES))


if __name__=="__main__":
    unittest.main()
