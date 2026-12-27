import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from xml.etree import ElementTree as ET
from urllib.parse import urlsplit
from cryptography.fernet import Fernet
import booksources30 as a
from bookcatalog30 import Release


class BookSources(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.ops=a.Operations(self.root,Fernet.generate_key())
        self.enterContext(patch.dict(os.environ,{"BA_BOOK30":"1","BA_BOOK30_LIVE":"0","BA_BOOK30_BIND":""}))
        self.enterContext(patch.object(a,"library",return_value=[]))
        self.backend=Mock(return_value={"version":"3.1"})
        self.lookup=Mock(return_value=[Release("456","Beispiel", "Die lange Fahrt (Hörbuch)",2,1000,"",True)])
        self.enterContext(patch.object(a,"source",return_value=(self.backend,self.lookup,"binding")))
        self.key="private-test-"+"2"*32
        self.save("listenarr",self.key)

    def save(self,name,key,**kwargs):
        p=dict(a.default(name),enabled=True,live=True)
        p.update(kwargs)
        return a.handle("save",dict(revision=a.state(self.ops)["revision"],service=name,key=key,profile=p),self.ops)

    def get(self,path,key=None):
        return a.dispatch(self.ops,"GET",path,{"X-Api-Key":key} if key else {},b"",None)[0]

    def test_scoped_profile(self):
        other="3"*32
        report=self.save("bookshelf",other)
        self.assertNotIn(other,json.dumps(report))
        self.assertNotIn(self.key.encode(),self.ops.db.read_bytes())
        self.assertTrue(report["credentials"]["listenarr"])
        with self.assertRaises(ValueError): self.save("readarr",self.key)
        with self.assertRaises(ValueError): self.save("readarr","")
        with self.assertRaises(ValueError): self.save("readarr","x"*32,tidarr_path="/incoming/../other")
        with self.assertRaises(ValueError): self.save("bookshelf","",sab_enabled=True,sab_category="listenarr")
        with self.assertRaises(ValueError): self.save("bookshelf","",interval=-1)
        with self.assertRaises(ValueError): a.handle("search",dict(service="listenarr",revision=1,query="title"),self.ops)
        self.assertTrue(self.save("bookshelf","")["credentials"]["bookshelf"])
        self.assertFalse(report["live_allowed"])

    def test_stock_listenarr_flattened_link(self):
        a.bookindex30.preview(dict(t="search",q="httpstidal.comalbum456"),{"client":"listenarr"},self.lookup)
        self.lookup.assert_called_once_with("https://tidal.com/album/456")
        self.get("/listenarr/api?t=caps",self.key)
        self.assertEqual(self.lookup.call_count,1)
        r=self.get("/api?mode=version&apikey="+self.key)
        self.assertIn("version",json.loads(r))

    def test_disabled_profile_does_not_issue_links(self):
        self.save("listenarr","",enabled=False,live=False)
        with self.assertRaises(a.booksab30.Fault): self.get("/listenarr/api?t=caps",self.key)

    def test_preview_and_descriptor(self):
        data=a.handle("search",dict(service="listenarr",query="lange Fahrt",revision=1),self.ops)
        self.assertTrue(data["results"][0]["accepted"])
        self.assertFalse((self.root/"book30"/"links.sqlite").exists())
        self.assertTrue(a.handle("test",dict(service="listenarr",revision=1),self.ops)["ok"])
        self.assertEqual(self.backend.call_count,2)
        xml=self.get("/listenarr/api?t=search&q=lange+Fahrt&cat=3030",self.key)
        self.assertNotIn(self.key.encode(),xml)
        path=urlsplit(ET.fromstring(xml).findtext("channel/item/link")).path
        self.assertIn(b"books-audio-spoken",self.get(path))
        with self.assertRaises(a.booksab30.Fault): self.get("/api?mode=addurl&name=http://invalid",self.key)
        self.save("chaptarr","4"*32)
        with self.assertRaises(a.booksab30.Fault): self.get(path.replace("listenarr","chaptarr"))
        self.save("listenarr","5"*32)
        with self.assertRaises(a.booksab30.Fault): self.get(path)
        with self.assertRaises(a.booksab30.Fault): self.get("/api?t=caps",self.key)

    def test_readmeabook_reconstructed_link(self):
        key="4"*32
        self.save("readmeabook",key)
        xml=self.get("/readmeabook/api?t=search&q=lange+Fahrt&cat=3030",key)
        link=urlsplit(ET.fromstring(xml).findtext("channel/item/link"))
        self.assertRegex(link.query,r"^t=get&id=[a-f0-9]{64}$")
        path=link.path+"?"+link.query
        with self.assertRaises(a.booksab30.Fault): self.get(path)
        with self.assertRaises(a.booksab30.Fault): self.get(path,self.key)
        self.assertIn(b"books-audio-spoken",self.get(path+"&apikey="+key))
        self.save("readmeabook","5"*32)
        with self.assertRaises(a.booksab30.Fault): self.get(path,"5"*32)

    def test_auth_and_request_bounds(self):
        with self.assertRaises(a.booksab30.Fault): self.get("/api?t=caps")
        for path in ("/api?mode=queue&t=search","/api?t=search&t=caps","/api?t=caps&apikey=bad",
                     "http://example.org/api?t=search","/api?t=search&q=%ff","/api?mode=addfile"):
            with self.subTest(path=path),self.assertRaises(ValueError): self.get(path,self.key)
        with self.assertRaises(ValueError): self.get("/readarr/api?t=caps",self.key)
        self.assertEqual(a.bindings(),{"127.0.0.1"})
        with patch.dict(os.environ,BA_BOOK30_BIND="0.0.0.0"), self.assertRaises(ValueError): a.bindings()

    def test_hard_failure_partial_body_and_throttle(self):
        client=a.Backend(a.folder(self.ops),dict(tidarr_url="http://tidarr:8484",country="DE"),dict(tidarr_key="t"*32))
        with patch.object(a.http.client,"HTTPConnection") as ctor:
            response=ctor.return_value.getresponse.return_value
            response.status=200
            response.getheader.return_value="identity"
            response.read.return_value=b'{"queue":[]}'
            response.length=1
            with self.assertRaises(OSError):client.search("ok")
            response.status=429
            response.getheader.return_value="10"
            with self.assertRaises(a.RateLimit):client.search("ok")
            with self.assertRaises(a.RateLimit):client.search("other")
            self.assertEqual(ctor.call_count,2)

    def test_queue_pages_fail_closed(self):
        client=a.Backend(self.root,{}, {})
        client.request=Mock(side_effect=[b'{"queue":[{"id":"7"}],"total":2}',b'{"queue":[],"total":2}'])
        with self.assertRaises(OSError):client.jobs(fresh=True)
        self.assertIsNone(client.page)
