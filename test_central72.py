"""Reproduce the catalogue, archive and high-volume failures from beta 71."""
import os
import threading
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import backup25
import catalog57
import managed40
import media69
import night69
import problems68 as problems
import series22
import test_catalog57
from operations22 import Operations


class Central(unittest.TestCase):
    def setUp(self):
        self.x = test_catalog57.Catalog()
        self.addCleanup(self.x.doCleanups)
        self.x.setUp()
        self.root = self.x.root
        self.enterContext(patch.dict(os.environ,ADMIN_STATE_DIR=str(self.root),BA22_STATE=str(self.root)))
        self.enterContext(patch.object(managed40,'selected',return_value=False))
        self.o = Operations(self.root,Fernet.generate_key())
        self.cfg = dict(problems.DEFAULT,library='observe',server='off',media='off')
        self.o.put(problems.CONFIG,self.cfg)
        self.ctx = dict(ops=self.o,root=self.root)
        self.x.ctx.update(notify=self.o.notify)

    def test_17_lost_source_keeps_four_target_conflicts(self):
        x=self.x
        book=test_catalog57.book
        x.source.items.extend([book(3,ids=[]),book(4,ids=['gr:2']),book(6,title='Band 1')])
        x.enroll()
        for failed in (False,True,True,False):
            x.source.failed=failed
            x.run_due()
            view=x.view()
            self.assertEqual(view["blocked"],4)
            self.assertEqual("warten" in view["reason"],failed)
            findings=list(media69._series(self.root/"series22.sqlite"))
            problems.observe(self.o,"library",findings,self.cfg)
            targets=[e for e in problems.read(self.o)["items"].values() if "Chaptarr" in e["item"]["title"]]
            self.assertEqual([e["state"] for e in targets],["review"])
        self.assertFalse(x.dest.writes)

    def test_18_only_approved_catalogue_identity_changes_archive(self):
        x=self.x
        x.command("save",config=x.config)
        x.command("preview")
        name=backup25.run(self.o,"settings")
        for service in catalog57.selected(x.config):
            x.command("confirm",service=service)
        diff=backup25.simulate(self.o,name)
        refs={item["name"] for item in diff["approvals"] if item["state"]!="unverändert"}
        self.assertEqual(refs,{"series22/catalog57.trust.listenarr","series22/catalog57.trust.chaptarr"})
        again=backup25.run(self.o,"settings")
        x.run_due()
        self.assertFalse([item for item in backup25.simulate(self.o,again)["approvals"] if item["state"]!="unverändert"])

    def test_24_large_series_count_bytes_and_cross_page_numbering(self):
        with series22.database(self.ctx) as db:
            series22.put(db,"baseline",True)
            series22.put(db,"summary",dict(status="completed",more=False))
            db.execute("BEGIN IMMEDIATE")
            for i in range(1,10002):
                series22.save(db,dict(id=str(i),series="A",title="Titel",book=dict(seriesNumber=str(i),
                    note="."*1800),source="/audio/A/Beispiel",fileCount=int(i!=9999),state="aligned"))
            db.commit()
            self.assertEqual(series22.status(db,{"view":"numbering"})["numbering"],1)
        with patch.object(problems,"scan_result",wraps=problems.scan_result) as progress:
            problems.tick(self.ctx,threading.Event())
        self.assertTrue(any("Teilprüfung" in call.args[2] for call in progress.call_args_list))
        b=problems.read(self.o)
        self.assertEqual(b["scans"]["library"]["message"],"Prüfung abgeschlossen")
        self.assertEqual([e["item"]["evidence"]["code"] for e in b["items"].values()],["series_empty"])

    def test_25_full_ledger_defers_without_stopping_next_scanner(self):
        p=problems
        self.cfg.update(night="observe")
        self.o.put(p.CONFIG,self.cfg)
        incoming=[dict(key=str(i),task="books.catalog",action="review",risk="read",reason="Offen",details={},
                       evidence={"count":1},title="Fall "+str(i),proposal="Prüfen") for i in range(1501)]
        p.observe(self.o,"library",incoming[:-1],self.cfg)
        with patch.object(media69,"scan",return_value=[incoming[-1]]),patch.object(night69,"scan",return_value=[]) as night:
            p.tick(self.ctx,threading.Event())
        self.assertTrue(night.called)
        b=p.read(self.o)
        self.assertIn("Teilprüfung",b["scans"]["library"]["message"])
        self.assertEqual(len(b["backlog72"]["library"]),1)
        rid=next(iter(b["backlog72"]["library"]))
        self.assertEqual(self.o.get(p.WAITING+rid),incoming[-1])
        p.observe(self.o,"library",[p.scanner_case("library",OSError())],self.cfg)
        self.assertEqual(len(p.read(self.o)["items"]),1502)
        p.observe(self.o,"library",[dict(incoming[0],state="resolved")],self.cfg)
        p.observe(self.o,"library",[],self.cfg)
        b=p.read(self.o)
        self.assertFalse(b["backlog72"]["library"])
        self.assertIsNone(self.o.get(p.WAITING+rid))
        self.assertEqual(b["items"][rid]["item"]["action"],"review")
        p.observe(self.o,"library",[incoming[-1]],self.cfg)
        self.assertEqual(p.read(self.o)["items"][rid]["item"],incoming[-1])
