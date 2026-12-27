import os
from unittest.mock import patch

import discovery25_triage as triage
import music_care as care
import music_clients
from test_discovery23_native import Case


class Queue(Case):
    def setUp(self):
        super().setUp()
        self.entry = {
            "title": "Title 2020",
            "id": 7,
            "movieId": 4,
            "downloadId": "file-1",
            "status": "completed",
            "protocol": "usenet",
            "downloadClient": "SABnzbd",
            "trackedDownloadState": "importFailed",
            "outputPath": "/downloads/job",
            "files": [{"path": "malware.exe"}],
        }
        self.episodes = [self.entry]
        self.album = {"id": 4, "title": "Title", "year": 2020}
        self.files = [{"path": "/downloads/job/malware.exe", "size": 100}]
        care.configure(
            self.ctx, {"service": "radarr", "url": "https://owner", "key": "test", "tags": ["75"]}
        )

        def remote(cfg, service, path, params=None):
            data = {
                "system/status": {"appName": "Radarr"},
                "rootfolder": [{"path": "/library"}],
                "queue": {"records": self.episodes, "totalRecords": len(self.episodes)},
                "movie": [self.album, {"id": 18, "title": "Titular", "year": 2004}],
                "movie/4": self.album,
                "manualimport": self.files,
            }
            return data[path.split("/", 3)[-1]]

        self.swap(care, "api", side_effect=remote)

    def step(self, action, **kw):
        return self.invoke("pow_" + action, service="radarr", **kw)

    def reject(self):
        result = self.step("imports")
        case = result["rows"][0]["case_id"]
        self.assertEqual(len(result["rows"][0]["alternatives"]), 2)
        r = self.step("queue_list")
        self.step("queue_mark", target="rejected", ids=[case], revision=r["revision"], confirm=True)
        return case

    def test_restore_keep_and_changed(self):
        for action in ("restore", "keep"):
            case = self.reject()
            args = {"case": case, "confirm": True, "revision": self.step("queue_list")["revision"]}
            if action == "restore":
                self.entry["downloadId"] = "other"
                with self.assertRaises(ValueError):
                    self.step("triage_restore", **args)
                self.entry["downloadId"] = "file-1"
            result = self.step("triage_" + action, **args)
            self.assertEqual(result["rows"][0]["status"], "suggested" if action == "restore" else "keep")

    def test_pack_and_mismatch(self):
        eps = [
            {
                "id": k,
                "title": "Ep" + str(k),
                "seriesId": 1,
                "seasonNumber": 1,
                "episodeNumber": k,
                "airDateUtc": "2020-01-01T10:00:00Z",
            }
            for k in (1, 2)
        ]
        files = [{"path": "dir/show.mkv", "episodes": [eps[0]]}]

        def get(route, **kw):
            return {"series/1": {"id": 1}, "episode": eps, "manualimport": files}[route]

        cfg, _ = care._profile(self.ctx, "radarr")
        x = dict(self.entry, seriesId=1, title="Show.S01.1080p")
        result = triage.coverage(get, cfg, x)
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["missing"], ["Ep2"])
        files.append(files[0])
        with self.assertRaises(ValueError):
            triage.coverage(get, cfg, x)
        hist = [
            {"eventType": "grabbed", "sourceTitle": "A", "movieId": 1, "downloadId": "movie"},
            {"eventType": "downloadFolderImported", "movieId": 4, "downloadId": "movie"},
        ]
        with patch("discovery24_packs.read_history", return_value=hist):
            self.assertEqual(self.step("triage_mismatch")["rows"][0]["imported"], [4])

    def test_change_stops_client_request(self):
        self.fake_client()
        case = self.reject()
        args = {"case": case, "mode": "both"}
        proof = self.step("triage_preview", **args)
        self.assertEqual(self.step("triage_files", case=case)["rows"][0]["name"], "malware.exe")
        with patch.object(triage, "request") as remote:
            for protocol in ("torrent", "unknown"):
                self.entry["protocol"] = protocol
                with self.assertRaises(ValueError):
                    self.step(
                        "triage_confirm", **args, confirm=True, key=proof["key"], phrase=proof["phrase"]
                    )
            self.entry["protocol"] = "usenet"
            self.files.append({"path": "/downloads/job/clean.mkv", "size": 100})
            with self.assertRaises(ValueError):
                self.step("triage_confirm", **args, confirm=True, key=proof["key"], phrase=proof["phrase"])
            remote.assert_not_called()

    def fake_client(self, kind="sabnzbd"):
        import music22

        self.inbox = self.root / "inbox"
        self.origin = self.inbox / "job" / "malware.exe"
        self.origin.parent.mkdir(parents=True)
        self.origin.write_bytes(b"X" * 100)
        os.utime(self.origin, (1, 1))
        self.swap(music22, "DOWNLOADS", self.inbox)
        name = "SABnzbd" if kind == "sabnzbd" else "NZBGet"
        self.entry["downloadClient"] = name
        if kind == "nzbget":
            self.entry["downloadId"] = "17"
        with music22.database(self.ctx) as db:
            db.put("config", dict(db.config, inbox="/downloads"))
            music_clients.configure(
                db,
                self.ctx,
                dict(
                    name=name,
                    kind=kind,
                    key="fake",
                    category="movie",
                    prefix="/downloads",
                    url="http://client",
                ),
            )
        self.sab = [dict(nzo_id="file-1", storage="/downloads/job", category="movie", status="Completed")]
        self.nzb = [dict(NZBID=17, FinalDir="/downloads/job", Category="movie", Status="SUCCESS/ALL")]
        self.client_unreachable = False
        self.partial = False
        self.client_requests = []

        def fetch(route, params=None, json=None, auth=None):
            if self.client_unreachable:
                raise TimeoutError("do not disclose key")
            if route == "/api":
                mode = params["mode"]
                self.client_requests.append(mode)
                self.assertIn(mode, ("history", "queue"))
                rows = self.sab if mode == "history" else []
                return {mode: dict(slots=rows, noofslots=len(rows) + int(self.partial))}
            self.assertEqual(route, "/jsonrpc")
            self.assertIn(json["method"], ("listgroups", "history"))
            self.client_requests.append(json["method"])
            return {"result": self.nzb if json["method"] == "history" else []}

        session = self.swap(music_clients, "Session").return_value
        session.fetch.side_effect = fetch

    def confirmed(self, mode="both"):
        args = dict(case=self.reject(), mode=mode)
        proof = self.step("triage_preview", **args)
        self.assertNotIn("_evidence", proof)
        return dict(args, confirm=True, key=proof["key"], phrase=proof["phrase"])

    def arr_remove(self, url, params, headers, method=None, status_only=False):
        self.assertEqual(method, "DELETE")
        self.assertEqual(params["removeFromClient"], "true")
        self.assertTrue(status_only)
        self.episodes = []
        return 204

    def test_sab_approval_requires_all_three_receipts_no_resend(self):
        self.fake_client()
        confirmed = self.confirmed()
        with patch.object(triage, "request", side_effect=self.arr_remove) as send:
            with self.assertRaisesRegex(ValueError, "noch im Client"):
                self.step("triage_confirm", **confirmed)
            self.sab = []
            with self.assertRaisesRegex(ValueError, "Dateien liegen noch"):
                self.step("triage_verify", case=confirmed["case"])
            self.origin.rename(self.root / "simulated-removal")
            self.client_unreachable = True
            with self.assertRaisesRegex(ValueError, "eindeutig prüfbar"):
                self.step("triage_verify", case=confirmed["case"])
            self.client_unreachable = False
            self.partial = True
            with self.assertRaises(ValueError):
                self.step("triage_verify", case=confirmed["case"])
            self.partial = False
            self.episodes = [dict(self.entry, id=88)]
            with self.assertRaisesRegex(ValueError, "in Arr"):
                self.step("triage_verify", case=confirmed["case"])
            self.episodes = []
            self.assertTrue(self.step("triage_verify", case=confirmed["case"])["files_verified"])
            with self.assertRaises(ValueError):
                self.step("triage_confirm", **confirmed)
            self.assertEqual(send.call_count, 1)

    def test_nzbget_verified_with_directory_removed(self):
        self.fake_client("nzbget")
        confirmed = self.confirmed("client")

        def send(*args, **kwargs):
            self.nzb = []
            self.origin.parent.rename(self.root / "simulated-removal")
            return self.arr_remove(*args, **kwargs)

        with patch.object(triage, "request", side_effect=send) as req:
            result = self.step("triage_confirm", **confirmed)
            self.assertTrue(result["client_verified"] and result["files_verified"] and result["removed"])
            self.assertEqual(result["count"], 1)
            self.assertEqual(req.call_count, 1)
            self.assertEqual(self.client_requests, ["listgroups", "history"] * 3)

    def test_request_timeout_preserves_encrypted_receipt_no_retry(self):
        self.fake_client()
        confirmed = self.confirmed()
        with patch.object(triage, "request", side_effect=TimeoutError) as send:
            with self.assertRaisesRegex(ValueError, "Nicht erneut senden"):
                self.step("triage_confirm", **confirmed)
            with self.assertRaisesRegex(ValueError, "bereits versendet"):
                self.step("triage_confirm", **confirmed)
            self.episodes = []
            self.sab = []
            self.origin.rename(self.root / "simulated-removal")
            self.assertTrue(self.step("triage_verify", case=confirmed["case"])["client_verified"])
            self.assertEqual(send.call_count, 1)

    def test_new_shared_path_during_recheck_cancels(self):
        self.fake_client()
        confirmed = self.confirmed()
        old = triage.removal.capture

        def capture(*args):
            proof = old(*args)
            self.episodes = [self.entry, dict(self.entry, id=9, downloadId="shared")]
            return proof

        with (
            patch.object(triage, "request") as send,
            patch.object(triage.removal, "capture", side_effect=capture),
        ):
            with self.assertRaisesRegex(ValueError, "Clientprüfung geändert"):
                self.step("triage_confirm", **confirmed)
            send.assert_not_called()

    def test_hidden_file_or_changed_client_or_replaced_root_suppresses_delete(self):
        self.fake_client()
        p = self.confirmed("client")
        with patch.object(triage, "request") as send:
            self.sab[0]["category"] = "other"
            with self.assertRaises(ValueError):
                self.step("triage_confirm", **p)
            self.sab[0]["category"] = "movie"
            extra = self.origin.with_name("hidden.jpg")
            extra.write_bytes(b"other")
            os.utime(extra, (1, 1))
            with self.assertRaisesRegex(ValueError, "Dateiliste"):
                self.step("triage_confirm", **p)
            extra.rename(self.root / "unrelated")
            self.inbox.rename(self.root / "old")
            self.inbox.mkdir()
            (self.root / "old" / "job").rename(self.inbox / "job")
            with self.assertRaises(ValueError):
                self.step("triage_confirm", **p)
            send.assert_not_called()

    def test_proof_blocks_missing_profile_and_ambiguous_client(self):
        case = self.reject()
        with patch.object(triage, "request") as send:
            with self.assertRaisesRegex(ValueError, "Profil"):
                self.step("triage_preview", case=case, mode="client")
            self.fake_client()
            self.sab.append(dict(self.sab[0], nzo_id="other"))
            with self.assertRaisesRegex(ValueError, "weiterer Auftrag"):
                self.step("triage_preview", case=case, mode="both")
            send.assert_not_called()

    def test_block_without_client_and_replay(self):
        args = {"case": self.reject(), "mode": "block"}
        preview = self.step("triage_preview", **args)

        def remove(url, params, headers, method=None, status_only=False):
            self.assertEqual(params["blocklist"], "true")
            self.assertEqual(params["removeFromClient"], "false")
            self.assertEqual(method, "DELETE")
            self.episodes = []
            return 204

        with patch.object(triage, "request", side_effect=remove) as req:
            confirmed = dict(args, key=preview["key"], phrase=preview["phrase"], confirm=True)
            with self.assertRaises(ValueError):
                self.step("triage_confirm", **dict(confirmed, phrase="wrong"))
            self.assertTrue(self.step("triage_confirm", **confirmed)["removed"])
            self.episodes = [self.entry]
            with self.assertRaises(ValueError):
                self.step("triage_confirm", **confirmed)
            self.assertEqual(req.call_count, 1)

    def test_missing_requires_external_evidence(self):
        case = self.reject()
        with self.assertRaises(ValueError):
            self.step("triage_preview", case=case, mode="missing")
        self.files = []
        with self.assertRaises(ValueError):
            self.step("triage_preview", case=case, mode="missing")
        self.entry["errorMessage"] = "folder not found"
        result = self.step("triage_preview", case=case, mode="missing")
        self.assertFalse(result["block"] or result["client"])

    def test_local_rejection_opt_in_and_keep(self):
        c = self.step("policy_get")
        self.step(
            "policy_save",
            revision=c["revision"],
            config=dict(c["config"], reject_unsafe=True),
            confirm=True,
        )
        with patch.object(triage, "request") as req:
            self.step("imports")
            latest = self.step("queue_list")
            self.assertEqual(latest["rows"][0]["status"], "rejected")
            self.step(
                "queue_mark",
                ids=[latest["rows"][0]["id"]],
                revision=latest["revision"],
                target="keep",
                confirm=True,
            )
            self.step("imports")
            self.assertEqual(self.step("queue_list")["rows"][0]["status"], "keep")
            req.assert_not_called()

    def test_background_pages_rotate_even_if_queue_order_changes(self):
        import time

        import discovery24_imports as audit
        import music22

        self.episodes = [dict(self.entry, id=k + 1, downloadId=str(k)) for k in range(50)]
        self.step("audit_save", revision=self.step("audit_state")["revision"], confirm=True, minutes=15)
        seen = set()
        for n in range(3):
            self.episodes.reverse()
            with (
                patch.object(time, "time", return_value=time.time() + n * 950),
                music22.database(self.ctx) as db,
            ):
                self.assertTrue(audit.tick(db, self.ctx))
            seen.update(row["case_id"] for row in self.step("audit_last")["rows"])
        self.assertEqual(len(seen), 50)

    def test_full_snapshot(self):
        def read(route, page, **kw):
            return {
                "totalRecords": 143,
                "records": [{"id": n} for n in range(1, 101)]
                if page == 1
                else [{"id": n} for n in range(101, 144)],
            }

        self.assertEqual(len(triage.pages(read)["records"]), 143)
        self.episodes = [dict(self.entry, id=k + 1, downloadId=str(k)) for k in range(50)]
        seen = set()
        page = {}
        for _ in range(3):
            r = self.step("imports", **page)
            seen.update(x["case_id"] for x in r["rows"])
            if r.get("offset"):
                page = {k: r[k] for k in ["offset", "stamp"]}
        self.assertEqual(len(seen), 50)
