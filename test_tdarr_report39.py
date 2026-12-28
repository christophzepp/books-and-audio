"""Public progress projection for the private host adapter."""
import datetime
import json
import unittest
from unittest.mock import patch

import night36
import night_host36 as host
import maintenance22 as m


class Summary(unittest.TestCase):
    def setUp(self):
        self.now=1800000000
        self.row=dict(at=self.now, state="completed", prepared=3, published=2,
                      stops=dict(sonarr=1, radarr=0, whisparr=0, **{"whisparr-v3":0}))

    def test_invalid_or_partial(self):
        for bad in [None,True,{},dict(state="done"),dict(at=self.now+10),dict(at=True),
                    dict(published=4),dict(prepared=1),dict(stops={"sonarr":1}),
                    dict(stops=dict(self.row["stops"],sonarr=2)),dict(stops=dict(self.row["stops"],radarr=True))]:
            value=dict(self.row,**bad) if bad and type(bad) is dict else bad
            self.assertIsNone(host.tdarr_summary(value,self.now))

    def test_no_private_payload_and_no_fabricated_host_status(self):
        current=datetime.datetime.fromtimestamp(self.now,night36.BERLIN)
        cfg=m.validate(m.DEFAULTS)
        receipt=dict(self.row,source="/private",log="secret")
        def read(name):
            if name=="/run/books-audio-tdarr39/status.json":return json.dumps(receipt).encode()
            raise FileNotFoundError()
        with patch.object(host.time,"time",return_value=self.now):
            sample=host.snapshot(read=read,units=lambda:({},{}) )
        self.assertEqual(sample["tdarr39"],self.row)
        self.assertEqual(night36.report(cfg,current,sample)["tdarr39"],self.row)
        self.assertIsNone(night36.report(cfg,current,dict(sample,timestamp=self.now-3600))["tdarr39"])
        self.assertIsNone(night36.report(cfg,current,{})["tdarr39"])
        self.assertEqual(host.tdarr_summary(dict(receipt,state="collecting"),self.now+3601)["state"],"unknown")
