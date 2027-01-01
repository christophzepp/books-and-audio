"""Monitoring reconciliation only. No live service or media access."""
import copy
import unittest
from unittest.mock import Mock
import ntfy35
import ntfy_host35
import retirement61

NOW = 1798790000
CID = "9" * 64
TEST = "books-audio-test-1234bcd-books-audio-1"
TARGET = "books-audio-test-1234bcd/books-audio"
UNIT = "books-audio-nachholen56-20261231-follow.service"


def row(**kw):
    return dict(dict(id=CID, status="running", health="", restarts=0, exit=0, oom=False,
                     target=TARGET, persistent=True), **kw)


class Monitor(unittest.TestCase):
    def setUp(self):
        self.cursor = {}
        self.now = NOW
        self.options = {}

    def step(self, key, data, **extra):
        self.now += 60
        reply = dict(state="ready", key=key, stamp=self.now, data=dict(data, **extra))
        before = copy.deepcopy(self.cursor)
        c, events, self.details = ntfy_host35.poll(Mock(return_value=reply), key, self.options, self.cursor)
        self.assertEqual(self.cursor, before)
        self.cursor = c
        return events

    def docker(self, entries, **kw):
        return self.step("docker", dict(rows=entries, gap=False, errors=[], pending=False,
                                        services={}, events=[], verified=True), **kw)

    def system(self, units, **kw):
        return self.step("systemd", dict(units=units, muted=[], verified=True), **kw)

    def test_test_stack_disappears_then_fails_under_new_id(self):
        self.docker({TEST:row()})
        self.assertFalse(self.docker({}))
        self.assertFalse(self.docker({}))
        self.assertNotIn(TEST, self.cursor["containers"])
        self.assertEqual(self.details["retired61"][0]["name"], TEST)
        self.assertNotIn(CID, str(self.details["retired61"]))
        self.assertFalse(self.docker({}))
        alarms=self.docker({TEST:row(id="b"*64, status="exited", exit=143)})
        self.assertEqual([x["kind"] for x in alarms], ["problem"])
        self.assertFalse(self.details["retired61"])

    def test_gaps_explicit_watch_and_unrelated_services(self):
        for args in (dict(errors=["x"]),dict(gap=True),dict(pending=True),dict(verified=False),
                     dict(services={TARGET:TEST})):
            self.setUp()
            self.docker({TEST:row()})
            self.docker({}, **args)
            self.docker({}, services=args.get("services",{}))
            self.assertFalse(self.details["retired61"])
            self.assertTrue(self.cursor["containers"][TEST]["down"])
        self.setUp()
        self.options["include"]=[TEST]
        self.docker({TEST:row()})
        for i in range(4):
            self.docker({})
            self.assertFalse(self.details["retired61"])

    def test_matching_name_does_not_hide_unrelated_target_or_event(self):
        for target in ("prod/books-audio", "", "books-audio-test-1234bcd/db"):
            self.setUp()
            self.docker({TEST:row(target=target)})
            self.docker({})
            self.assertEqual(len(self.docker({})),1)
        self.setUp()
        self.docker({TEST:row()})
        self.docker({})
        self.assertTrue(self.docker({},events=[[self.now+1,CID,TEST,"oom",137]]))
        for _ in range(3):
            self.docker({})
            self.assertFalse(self.details["retired61"])
            self.assertTrue(self.cursor["containers"][TEST]["down"])

    def test_old_inactive_instance_can_only_retire_with_exact_proof(self):
        created={"server":row(status="created",target="project/service")}
        self.docker(created)
        self.docker(created)
        self.assertTrue(self.cursor["containers"]["server"]["down"])
        proof=dict(mode="created",target="project/service",id=CID)
        for bad in (dict(proof,id="8"*64), dict(proof,mode="gone"), dict(proof,target="x/y")):
            with self.assertRaises(ValueError):
                retirement61.reviewed("docker",self.cursor,{"server":bad},self.now)
        self.cursor=retirement61.reviewed("docker",self.cursor,{"server":proof},self.now)
        for _ in range(3):
            self.assertFalse(self.docker(created))
        self.assertFalse(self.cursor["containers"])
        self.assertEqual(self.details["containers"],{"server":"created"})
        self.options["auto_cleanup"]=False
        self.docker(created)
        self.assertTrue(self.cursor["containers"]["server"]["down"])
        self.options.clear()
        self.docker(created)
        self.docker(created)
        self.assertFalse(self.cursor["containers"])
        self.assertFalse(self.docker({"server":row(target="project/service")}))
        self.assertEqual(len(self.docker({"server":row(target="project/service",health="unhealthy")})),1)
        self.assertFalse(self.details["retired61"])

    def test_removed_reviewed_then_required(self):
        self.docker({"server":row(target="prod/app")})
        self.docker({})
        self.docker({})
        self.cursor=retirement61.reviewed("docker", self.cursor,
                    {"server":dict(mode="gone",target="prod/app",id=CID)}, self.now)
        for _ in range(2):
            self.assertFalse(self.docker({}))
        self.assertFalse(self.cursor["containers"])
        self.docker({}, services={"prod/app":"server"})
        self.assertTrue(self.docker({}, services={"prod/app":"server"}))

    def test_only_absent_non_failed_jobs(self):
        self.system({UNIT:"running","permanent.service":"running"})
        self.assertEqual(len(self.system({})), 1)
        self.assertFalse(self.system({}))
        self.assertEqual(self.cursor["units"],{"permanent.service":"stopped"})
        self.assertNotIn(UNIT,self.cursor["daemons"])
        self.assertEqual(self.details["retired61"][0]["name"], UNIT)
        self.assertEqual(len(self.system({UNIT:"failed"})), 1)
        self.assertNotIn("retired61",self.cursor)
        for state in ("failed","idle"):
            self.setUp()
            self.system({UNIT:"running"})
            self.assertTrue(self.system({UNIT:state}))
            for _ in range(3):
                self.system({UNIT:state} if state=="idle" else {})
                self.assertIn(UNIT,self.cursor["units"])
                self.assertFalse(self.details["retired61"])

    def test_toggle_preserves_watch_identity(self):
        w=next(w for w in ntfy35.defaults()["watches"] if w["kind"]=="docker")
        changed=ntfy35.watch(dict(w,auto_cleanup=False),[w["category"]])
        self.assertFalse(changed["auto_cleanup"])
        self.assertEqual(ntfy35._source(ntfy35.watch(w,[w["category"]])),ntfy35._source(changed))
        self.assertNotIn("auto_cleanup",ntfy35.watch(w,[w["category"]]))

    def test_activity_during_probation_and_after_retirement(self):
        for passes in (1, 2):
            for event in ("die", "unhealthy", "restart", "oom", None):
                self.setUp()
                self.docker({"server":row(status="created",target="project/service")})
                self.cursor=retirement61.reviewed("docker",self.cursor,
                   {"server":dict(mode="created",target="project/service",id=CID)},self.now)
                for _ in range(passes):
                    self.docker({"server":row(status="created",target="project/service")})
                if event:
                    warnings=self.docker({},events=[[self.now+1,CID,"server",event,7]])
                else:
                    warnings=self.docker({"server":row(id="b"*64,target="project/service",status="exited",exit=7)})
                self.assertEqual(len(warnings),1,(passes,event))
                self.assertFalse(self.details["retired61"])
