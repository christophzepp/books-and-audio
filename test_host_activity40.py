"""No external calls. Test the evidence contract with incomplete and invalid queues."""
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, MagicMock, patch
import tempfile

import host22
import host_probe22
import host_activity40 as d
import host38
import media_adapter36
import night36


class ResourceProof(TestCase):
    def setUp(self):
        self.queue = dict(status="Idle", slots=[], noofslots=0, paused=False)
        self.native = dict(total=1, offset=0, queue=[dict(id="a", status="finished")])
        self.config = {name:dict(port=i+8000, key_file=name) for i,name in enumerate(d.SOURCES)}

    def test_known_idle(self):
        def read(source,*_):
            return self.native if source=="tidarr" else {"queue":self.queue}
        self.assertTrue(d.idle(d.download_state(self.config,str,read)))
        self.native["queue"][0]["status"]="processing"
        self.assertFalse(d.idle(d.download_state(self.config,str,read)))
        self.native["queue"][0]["status"]="error"
        self.assertTrue(d.idle(d.download_state(self.config,str,read)))
        self.native["total"]=2
        self.assertEqual(d.download_state(self.config,str,read)["tidarr"],"unknown")

    def test_no_fallback_to_idle(self):
        for config in ({}, self.config):
            self.assertFalse(d.idle(d.download_state(config,str,Mock(side_effect=TimeoutError))))
        for option in (dict(paused=True),dict(slots=[{}]),dict(noofslots=3)):
            self.assertEqual(d.classify("sabnzbd",dict(queue=dict(self.queue,**option))),"busy")
        for option in (dict(status="Scanning"),dict(noofslots=False)):
            with self.assertRaises(ValueError):
                d.classify("sabnzbd",dict(queue=dict(self.queue,**option)))

    def test_no_url_credentials_or_redirects(self):
        for name in d.SOURCES:
            client=MagicMock()
            response=client.getresponse.return_value.__enter__.return_value
            response.status=200
            response.read.return_value=b'{"queue":[]}'
            response.length=0
            factory=Mock(return_value=client)
            self.assertEqual(d.query(name,8080,"private",factory),{"queue":[]})
            factory.assert_called_once_with("127.0.0.1",8080,timeout=3)
            self.assertNotIn("private",client.request.call_args.args[1])
            response.status=302
            with self.assertRaises(ValueError):
                d.query(name,8080,"private",factory)
            self.assertEqual(client.close.call_count,2)

    def test_probe_restricts_unknown_source(self):
        sample=dict(timestamp=20,heavy_busy=False,busy=[],downloads40=dict(tidarr="idle",sabnzbd="unknown"))
        self.assertEqual(host_probe22.resources(sample,25)["busy"],["downloads"])
        self.assertEqual(sample["busy"],[])
        with self.assertRaises(ValueError):
            host_probe22.resources(dict(sample,downloads40=dict(tidarr="unknown")),25)

    def test_observer_cannot_execute(self):
        with tempfile.TemporaryDirectory() as d:
            cfg=dict(owner="x",execution38=True,compare_only40=True,approved=night36.approvals())
            bridge=host22.Bridge(cfg,Path(d)/"db",lambda _:dict())
            self.assertIs(bridge.snapshot()["compare_only40"],True)
            with patch.object(host38,"timer_active",return_value=True):
                test=host38.request(bridge.authority)
                self.assertEqual(bridge.dispatch(test)["state"],"done")
            for op in ("result","replacement","execute"):
                self.assertEqual(bridge.dispatch(dict(op=op,id="0"*64,task="neutarr_handoff")),{})

    def test_journal_fallback_is_not_handoff_success(self):
        with tempfile.TemporaryDirectory() as root:
            runner=Mock(STATE=Path(root))
            runner.neutarr_night.night.return_value="2026-03-19"
            job=dict(night="2026-03-19")
            runner.neutarr_night.inspect_engine.return_value={"open_jobs":["a"]}
            with self.assertRaises(ValueError):
                media_adapter36.neutarr(runner,"handoff",job,{})
            (Path(root)/"neutarr-2026-03-19.json").write_text(json.dumps(dict(night=job["night"],
                handoff=dict(status="deferred",reason="engine_unavailable_journal_clear"))))
            self.assertEqual(media_adapter36.neutarr(runner,"handoff",job,{}),"deferred")
