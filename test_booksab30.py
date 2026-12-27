"""Offline SAB contract, identity, migration and restart tests. No media retrieval."""
import concurrent.futures
import contextlib
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import booksab30 as sab

TOKEN = "a" * 64
OLD_TOKEN = "b" * 32
OLD_JOB = "LISTENARR_TIDARR_" + "C" * 32
TITLE = "Reihe - Folge 42: Beispiel [FLAC]"
RELEASE = ("42", "lossless", TITLE, "Reihe", "Folge 42: Beispiel", 2)
PRIVATE = sab.nzb(TOKEN, TITLE)
NORMAL = (b'<?xml version="1.0"?>\n<!DOCTYPE nzb PUBLIC "-//newzBin//DTD NZB 1.0//EN" '
          b'"http://www.newzbin.com/DTD/nzb/nzb-1.0.dtd">\n<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">'
          b'<file subject="Chapter"><segments><segment bytes="123" number="1">example</segment>'
          b'</segments></file></nzb>')


def current(**extra):
    return {"id": 42, "source": "lidarr", "artist": RELEASE[3], "title": RELEASE[4],
            "type": "album", "quality": "high", "status": "download", **extra}


class Adapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.staging = self.root / "complete/tidarr"
        self.staging.mkdir(parents=True)
        self.profile = {"client": "listenarr", "category": "listenarr-tidarr", "sab_category": "listenarr",
                        "live": True, "sab_enabled": True, "base_url": "http://books:8983/listenarr",
                        "tidarr_path": "/downloads/tidarr", "staging": str(self.staging),
                        "legacy_url": "http://listenarr-tidarr:8080"}
        self.queue = []
        self.native = None
        self.sab = []
        self.actions = []
        self.descriptor = b'<nzb><head><meta type="title">Tidarr Album 42|lossless</meta></head></nzb>'
        self.normal_ack = {"status": True, "nzo_ids": ["SABnzbd_nzo_abc"], "apikey": "private"}
        self.post_failure = None
        self.ack = {"status": True, "nzo_ids": ["tidarr_nzo_42"]}

    def upstream(self, service, params, body, mime):
        self.actions.append((service, params, body, mime))
        if service == "native":
            return self.native if self.native is not None else {
                "queue": self.queue, "offset": 0, "total": len(self.queue)}
        if service == "descriptor":
            self.assertEqual(params, {"id": "42", "quality": "lossless"})
            return self.descriptor
        if service == "tidarr":
            self.assertEqual(params, {"mode": "addfile", "output": "json"})
            self.assertEqual(sab._multipart(body, mime), self.descriptor)
            if self.post_failure:
                raise self.post_failure
            self.queue.append(current())
            return self.ack
        self.assertEqual(service, "sab")
        if params["mode"] == "addfile":
            self.assertEqual(sab._multipart(body, mime), NORMAL)
            return self.normal_ack
        return {params["mode"]: {"slots": self.sab, "apikey": "private"}}

    def resolve(self, token):
        if token != TOKEN:
            raise sab.Fault(404, "Unknown release")
        return RELEASE

    def request(self, mode, profile=None, body=b"", mime="", **params):
        return sab.handle(dict(mode=mode, **params), body, mime, profile or self.profile,
                          self.state, self.upstream, self.resolve)

    def send(self, data=PRIVATE, **params):
        body, mime = sab._pack(data)
        return self.request("addfile", body=body, mime=mime, **params)

    def slots(self, mode="history", **params):
        return self.request(mode, **params)[mode]["slots"]

    def posts(self):
        return [s for s, p, _, _ in self.actions if p.get("mode") == "addfile"]

    def other(self):
        return dict(self.profile, client="chaptarr")

    def legacy(self, hidden=0):
        with contextlib.closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db, db:
            db.execute("CREATE TABLE releases(album_id,token,artist,album,tracks,seen,job,submitted,completed,hidden)")
            db.execute("INSERT INTO releases VALUES(?,?,?,?,?,?,?,?,?,?)",
                       ("42", OLD_TOKEN, RELEASE[3], RELEASE[4], 2, 1, OLD_JOB, 20, 0, hidden))
            db.execute("INSERT INTO releases VALUES('43',?,'Example','Hörbuch',1,1,NULL,0,0,0)", ("d"*32,))

    def test_submit_confirm_replay_and_isolate(self):
        result = self.send(cat="listenarr", apikey="private")
        job = result["nzo_ids"][0]
        self.assertRegex(job, "^LISTENARR_TIDARR_[0-9A-F]{32}$")
        self.assertEqual(self.posts(), ["tidarr"])
        self.assertEqual(sab.owned_ids(self.state), {"tidarr_nzo_42"})
        self.assertEqual(self.send(cat="listenarr-tidarr"), result)
        self.assertEqual(self.request("addurl", name=f'http://books:8983/listenarr/nzb/{TOKEN}.nzb'), result)
        self.assertEqual(self.posts(), ["tidarr"])
        self.queue.append(current(id=43, artist="Unrelated"))
        visible = self.slots("queue")
        self.assertEqual(len(visible), 1)
        self.assertEqual((visible[0]["nzo_id"], visible[0]["cat"], visible[0]["filename"]),
                         (job, "listenarr", TITLE))
        self.assertEqual(self.slots("queue", nzo_ids=job.lower()), visible)
        self.assertEqual(self.slots("queue", nzo_ids="tidarr_nzo_42"), [])
        self.assertEqual(self.slots("queue", profile=self.other()), [])
        self.assertEqual(self.slots(), [])
        with self.assertRaises(sab.Fault):
            self.send(profile=self.other())
        self.assertEqual(self.posts(), ["tidarr"])
        self.assertNotIn("private", str(self.actions))

    def test_completion_count_mapping_shadow_and_audio_gate(self):
        self.send()
        self.queue[:] = [current(status="finished")]
        folder = self.staging / "42"
        folder.mkdir()
        (folder / "1.flac").write_bytes(b"synthetic fixture")
        self.assertEqual(self.slots()[0]["status"], "Failed")
        (folder / "2.FLAC").write_bytes(b"demo")
        slot = self.slots()[0]
        self.assertEqual((slot["status"], slot["bytes"], slot["storage"]),
                         ("Completed", 21, "/downloads/tidarr/42"))
        self.assertEqual(self.slots()[0]["completed"], slot["completed"])
        self.assertFalse(self.slots("queue"))
        checking = dict(self.profile, gate_status=lambda source, row: "checking")
        verified = self.slots(profile=checking)[0]
        self.assertEqual((verified["status"], verified["storage"]), ("Verifying", ""))
        (folder / "3.mp3").write_bytes(b"mixed")
        self.assertEqual(self.slots()[0]["storage"], "")
        (folder / "3.mp3").unlink()
        (folder / "nested").symlink_to(self.root)
        self.assertEqual(self.slots()[0]["storage"], "")
        (folder / "nested").unlink()
        (folder / "cover.jpg").symlink_to(self.root / "not-present")
        self.assertEqual(self.slots()[0]["storage"], "")

    def test_unrelated_or_incomplete_queue_never_enqueues(self):
        for entry in (current(), current(source="manual"), current(type="track"), current(quality="max")):
            self.queue[:] = [entry]
            with self.assertRaises(sab.Fault):
                self.send()
        for malformed in ({"offset": 1, "queue": [], "total": 0},
                          {"offset": 0, "queue": [], "total": 1},
                          {"offset": 0, "queue": [current(), current()], "total": 2}):
            self.native = malformed
            with self.assertRaises(sab.Fault):
                self.send()
        self.assertEqual(self.posts(), [])
        self.assertFalse(sab.owned_ids(self.state))

    def test_existing_lidarr_job_and_stale_or_ambiguous_identity(self):
        self.queue[:] = [current(status="finished")]
        with self.assertRaises(sab.Fault):
            self.send()
        self.assertFalse(sab.owned_ids(self.state))
        self.legacy()
        sab.import_legacy(self.state)
        for stale in (current(status="unknown"), current(status="error"),
                      current(title="A prior music album", status="finished")):
            self.queue[:] = [stale]
            with self.assertRaises(sab.Fault):
                self.send()
            self.assertEqual(self.slots()[0]["status"], "Failed")
            self.assertEqual(self.slots()[0]["storage"], "")
        self.queue[:] = [current(), current(id="42")]
        with self.assertRaises(sab.Fault):
            self.slots("queue")
        self.assertEqual(self.posts(), [])

    def test_standalone_catalog_is_not_a_legacy_adapter(self):
        with contextlib.closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db, db:
            db.execute("CREATE TABLE verified_catalog(id)")
        self.assertEqual(sab.import_legacy(self.state), 0)
        self.assertFalse(sab.owned_ids(self.state))

    def test_changed_staging_or_bad_native_descriptor_blocks_submit(self):
        (self.staging / "42").symlink_to(self.root / "not-present")
        with self.assertRaises(sab.Fault):
            self.send()
        (self.staging / "42").unlink()
        for bad in (self.descriptor.replace(b"42", b"43"), self.descriptor * 2, b"wrong"):
            self.descriptor = bad
            with self.assertRaises(sab.Fault):
                self.send()
        self.assertFalse(sab.owned_ids(self.state))
        self.assertEqual(self.posts(), [])

    def test_uncertain_ack_recovered_only_by_native_readback(self):
        self.post_failure = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.send()
        for row in (None, current(source="other"), current(artist="Other"), current(title="Other"),
                    current(type="other"), current(quality="max")):
            self.queue[:] = [] if row is None else [row]
            with self.assertRaises(sab.Fault):
                self.send()
        self.queue[:] = [current()]
        self.assertEqual(self.send()["nzo_ids"], [self.slots("queue")[0]["nzo_id"]])
        self.assertEqual(self.posts(), ["tidarr"])

    def test_explicit_rate_limit_releases_reservation(self):
        self.post_failure = sab.Fault(429, "Rate limited")
        with self.assertRaises(sab.Fault) as ctx:
            self.send()
        self.assertEqual(ctx.exception.status, 429)
        self.assertFalse(sab.owned_ids(self.state))
        self.post_failure = None
        self.assertTrue(self.send()["status"])

    def test_wrong_ack_never_reposts(self):
        self.ack["nzo_ids"] = ["tidarr_nzo_unknown"]
        with self.assertRaises(sab.Fault):
            self.send()
        self.assertTrue(self.send()["status"])
        self.assertEqual(self.posts(), ["tidarr"])

    def test_concurrent_submission_cannot_create_two_jobs(self):
        barrier = threading.Barrier(2)
        upstream = self.upstream
        def submit(profile):
            def race(service, *args):
                if service == "descriptor":
                    barrier.wait(timeout=3)
                return upstream(service, *args)
            body, mime = sab._pack(PRIVATE)
            try:
                return sab.handle({"mode": "addfile"}, body, mime, profile, self.state, race, self.resolve)
            except sab.Fault as exc:
                return exc.status
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            result = list(pool.map(submit, [self.profile, self.other()]))
        self.assertEqual(result.count(409), 1)
        self.assertEqual(self.posts(), ["tidarr"])

    def test_auth_scope_no_foreign_url_no_downgrade(self):
        for bad in (b"", b"invalid", b"<nzb/>", self.descriptor,
                    PRIVATE + b" ", PRIVATE.replace(b"a"*64, b"a"*63),
                    PRIVATE.replace(b"a"*64, b"b"*64), PRIVATE + NORMAL,
                    NORMAL.replace(b"<file", b'<meta type="listenarr-tidarr"/> <file')):
            with self.assertRaises(sab.Fault):
                self.send(bad)
        for url in (f"http://elsewhere/nzb/{TOKEN}.nzb",
                    f"http://books:8983/listenarr/nzb/{TOKEN}.nzb?apikey=new",
                    f"http://books:8983/chaptarr/nzb/{TOKEN}.nzb"):
            with self.assertRaises(sab.Fault):
                self.request("addurl", name=url)
        with self.assertRaises(sab.Fault):
            self.send(cat="movies")
        for payload in (NORMAL, PRIVATE):
            with self.assertRaises(sab.Fault):
                self.send(payload, profile=dict(self.profile, live=False))
        self.assertEqual(self.actions, [])

    def test_legacy_replay_preserves_ids_and_ignores_foreign_ids(self):
        self.legacy()
        before = (self.state / "jobs.sqlite3").read_bytes()
        self.assertEqual(sab.import_legacy(self.state), 1)
        self.queue[:] = [current()]
        legacy = dict(self.profile, legacy_only=True)
        slot = self.slots("queue", profile=legacy)[0]
        self.assertEqual((slot["cat"], slot["nzo_id"]), ("listenarr-tidarr", OLD_JOB))
        xml = sab.legacy_nzb(self.state, OLD_TOKEN)
        self.assertEqual(xml, sab._descriptor(OLD_TOKEN, "listenarr-tidarr"))
        self.assertEqual(self.send(xml)["nzo_ids"], [OLD_JOB])
        url = f"http://listenarr-tidarr:8080/grab/{OLD_TOKEN}.nzb?apikey=sample"
        self.assertEqual(self.request("addurl", name=url)["nzo_ids"], [OLD_JOB])
        with self.assertRaises(sab.Fault):
            self.send(xml, profile=self.other())
        with self.assertRaises(sab.Fault):
            self.request("queue", name="delete", value=OLD_JOB, profile=self.other())
        with self.assertRaises(sab.Fault):
            self.request("queue", name="delete", value=OLD_JOB, profile=dict(legacy, live=False))
        self.assertTrue(self.request("queue", name="delete", value=OLD_JOB, del_files="1")["status"])
        self.assertEqual(sab.import_legacy(self.state), 1)
        self.assertEqual(self.slots("queue"), [])
        self.assertEqual(sab.owned_ids(self.state), {"tidarr_nzo_42"})
        self.assertEqual(before, (self.state / "jobs.sqlite3").read_bytes())
        self.assertEqual(self.posts(), [])

    def test_refreshed_snapshot_and_gate_only_on_new_jobs(self):
        self.legacy()
        sab.import_legacy(self.state)
        self.queue[:] = [current(status="finished")]
        folder = self.staging / "42"
        folder.mkdir()
        for i in ("1", "2"):
            (folder / (i + ".flac")).write_bytes(b"fixture")
        legacy = dict(self.profile, legacy_only=True, live=False,
                      gate_status=lambda *_: self.fail("Never re-decode inherited history"))
        row = self.slots(profile=legacy, nzo_id=OLD_JOB)[0]
        self.assertEqual(row["status"], "Completed")
        self.assertEqual(self.slots(profile=legacy, nzo_id="foreign"), [])
        with contextlib.closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db, db:
            db.execute("UPDATE releases SET completed=77 WHERE album_id='42'")
            db.execute("UPDATE releases SET job='NEW_JOB',submitted=78 WHERE album_id='43'")
        self.assertEqual(sab.import_legacy(self.state), 2)
        slot = self.slots(profile=legacy, nzo_ids=OLD_JOB)[0]
        self.assertEqual(slot["completed"], 77)
        self.assertEqual(sab.owned_ids(self.state), {"tidarr_nzo_42", "tidarr_nzo_43"})
        with contextlib.closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db, db:
            db.execute("UPDATE releases SET hidden=1 WHERE album_id='42'")
        self.assertEqual(sab.import_legacy(self.state), 2)
        self.assertEqual(self.slots(profile=legacy, nzo_ids=OLD_JOB), [])

    def test_migration_refuses_concurrent_changes(self):
        self.legacy()
        sab.import_legacy(self.state)
        self.request("history", name="delete", value=OLD_JOB)
        with contextlib.closing(sqlite3.connect(self.state / "jobs.sqlite3")) as db, db:
            db.execute("UPDATE releases SET completed=80 WHERE album_id='42'")
        with self.assertRaises(sab.Fault):
            sab.import_legacy(self.state)
        self.queue[:] = [current()]
        self.assertEqual(self.slots("queue"), [])

    def test_cooldown_dismissal_and_retired_legacy_ids(self):
        self.legacy(hidden=1)
        sab.import_legacy(self.state)
        with patch.object(time, "time", return_value=200):
            with self.assertRaises(sab.Fault):
                self.send()
        result = self.send()
        self.assertNotEqual(result["nzo_ids"], [OLD_JOB])
        self.assertEqual(sab.import_legacy(self.state), 1)
        self.assertEqual(self.slots("queue", nzo_id=OLD_JOB), [])
        self.assertEqual(self.slots("queue", profile=dict(self.profile, legacy_only=True)), [])
        self.assertEqual(self.slots("queue")[0]["nzo_id"], result["nzo_ids"][0])

    def test_ordinary_sab_opaque_forwarding_scope_and_path(self):
        ack = self.send(NORMAL, cat="listenarr-tidarr", nzbname=TITLE, priority="1", apikey="private")
        self.assertEqual(ack, {"status": True, "nzo_ids": ["SABnzbd_nzo_abc"]})
        self.assertEqual(self.actions[-1][1], dict(mode="addfile", output="json", cat="listenarr",
                                                  nzbname=TITLE, priority="1"))
        self.assertEqual(self.send(NORMAL), ack)
        with self.assertRaises(sab.Fault):
            self.send(NORMAL, profile=self.other())
        self.sab[:] = [
            {"nzo_id": "SABnzbd_nzo_abc", "name": TITLE, "storage": "/ssd_downloads/complete/books/title",
             "status": "Completed", "category": "listenarr", "script_log": "private"},
            {"nzo_id": "other", "category": "listenarr", "status": "Completed"}]
        slot = self.slots(profile=dict(self.profile, sab_path="/data"))[0]
        self.assertEqual(slot["storage"], "/data/books/title")
        self.assertNotIn("private", str(slot))
        self.assertEqual(self.slots(profile=self.other()), [])
        self.assertEqual(self.slots(profile=dict(self.profile, legacy_only=True)), [])
        self.assertEqual(self.posts(), ["sab"])
        for path in ("/ssd_downloads/complete/../elsewhere", "/ssd_downloads/complete/tidarr/1", "/etc/test"):
            self.sab[0]["storage"] = path
            with self.assertRaises(sab.Fault):
                self.slots()

    def test_regular_sab_seed_and_paging(self):
        sab.seed_sab(self.state, "listenarr", ["SAB1", "SAB2"])
        with self.assertRaises(sab.Fault):
            sab.seed_sab(self.state, "readarr", ["SAB2"])
        self.sab[:] = [{"nzo_id": job, "cat": "listenarr", "status": "Downloading"}
                       for job in ("SAB1", "SAB2", "foreign")]
        page = self.request("queue", start="1", limit="1")["queue"]
        self.assertEqual(page["noofslots"], 2)
        self.assertEqual([x["nzo_id"] for x in page["slots"]], ["SAB2"])
        self.assertEqual(self.slots("queue", nzo_ids="sab1")[0]["nzo_id"], "SAB1")

    def test_bulk_queue_filters_unknown_jobs(self):
        sab.seed_sab(self.state, "listenarr", ["SAB"+str(i) for i in range(970)])
        self.sab[:] = [{"nzo_id": job, "cat": "listenarr", "status": "Downloading"}
                       for job in ("SAB969","foreign")]
        self.assertEqual([x["nzo_id"] for x in self.slots("queue")], ["SAB969"])
        self.assertEqual(sum(call[0]=="sab" for call in self.actions), 1)

    def test_real_sab_page_limits_and_truncation(self):
        ids = ["SAB"+str(i) for i in range(917)]
        sab.seed_sab(self.state, "listenarr", ids)
        entries = [{"nzo_id":i, "category":"listenarr", "status":"Failed"} for i in ids[:513]]
        entries += [{"nzo_id":"other","category":"listenarr","status":"Failed"}]
        requests = []
        def page(service, args, body, mime):
            start = int(args["start"])
            requests.append(start)
            self.assertGreater(int(args["limit"]), 0)
            return {"history":{"noofslots":len(entries), "slots":entries[start:start+20]}}
        self.upstream = page
        result = self.slots("history")
        self.assertEqual(len(result), 513)
        self.assertEqual(requests, list(range(0, 514, 20)))
        for last in ([], entries[:1]):
            self.upstream = lambda *a: {"history":{"noofslots":514, "slots":last}}
            with self.assertRaises(sab.Fault): self.slots("history")

    def test_scope_and_non_mutating_config(self):
        self.assertEqual(self.request("get_cats")["categories"], ["listenarr-tidarr", "listenarr"])
        self.assertEqual(self.request("get_config")["config"]["misc"]["complete_dir"], "/downloads/tidarr")
        for mode, params in (("retry", {}), ("queue", {"name": "pause"}),
                             ("history", {"value": "all"}), ("browse", {"name": "/etc"})):
            with self.assertRaises(sab.Fault):
                self.request(mode, **params)
        self.assertEqual(self.actions, [])

    def test_readmeabook_body_key_and_category_ownership(self):
        profile = dict(self.profile, client="readmeabook", category="rmab", sab_enabled=False)
        config = self.request("get_config", profile=profile)["config"]
        self.assertEqual([x["name"] for x in config["categories"]], ["*", "rmab"])
        fields = {"mode":"addfile", "cat":"rmab", "priority":"0", "pp":"3",
                  "output":"json", "apikey":"local-only"}
        file = (b'--form\r\nContent-Disposition: form-data; name="nzbfile"; filename="example.nzb"\r\n'
                b'Content-Type: application/x-nzb\r\n\r\n' + PRIVATE + b'\r\n')
        data = b"".join((f'--form\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n').encode()
                        for k, v in fields.items())
        raw = file + data + b'--form--\r\n'
        mime = "multipart/form-data; boundary=form"
        for bad in (data+raw, file+raw, raw.replace(b"addfile", b"delete"), raw.replace(b"apikey", b"bogus")):
            with self.assertRaises(sab.Fault):
                sab.normalize_upload(mime, bad)
        args, body, content_type = sab.normalize_upload(mime, raw)
        self.assertEqual(args.pop("apikey"), "local-only")
        self.assertNotIn(b"local-only", body)
        ack = sab.handle(args, body, content_type, profile, self.state, self.upstream, self.resolve)
        self.assertEqual(self.slots("queue", profile=profile)[0]["nzo_id"], ack["nzo_ids"][0])
        self.assertNotIn("local-only", str(self.actions))
        with self.assertRaises(sab.Fault):
            self.request("set_config", profile=profile, section="categories")

    def test_shelfmark_addfile_and_direct_addurl_cannot_double_submit(self):
        profile = dict(self.profile, client="shelfmark", category="shelfmark", sab_enabled=False,
                       base_url="http://books:8983/shelfmark")
        ack = self.send(profile=profile, cat="shelfmark", nzbname=TITLE)
        retry = self.request("addurl", profile=profile, cat="shelfmark", nzbname=TITLE,
                             name=f"http://books:8983/shelfmark/nzb/{TOKEN}.nzb")
        self.assertEqual(ack, retry)
        with self.assertRaises(sab.Fault):
            self.request("addurl", profile=profile, name="http://prowlarr:9696/opaque-id")
        self.assertEqual(self.posts(), ["tidarr"])
