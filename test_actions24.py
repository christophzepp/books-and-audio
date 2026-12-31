"""Temporary stores, fixtures and the real pinned arr engine. No real library or AI endpoint."""

import os
import io
import base64
import test_admin_web
import mcp_access24
import mcp_stdio24
from admin_account24 import TOTP, SHA1
import json
import time
import unittest
from unittest.mock import patch
import ai22
import arr23
import arr_archive24
import discard24
import mcp22
import mcp_actions24 as once
import music22
import music_metadata
import test_ai22
import test_arr23


class Policy(unittest.TestCase):
    call = test_ai22.Policy.call
    profile = test_ai22.Policy.profile
    task = test_ai22.Policy.task

    def setUp(self):
        test_ai22.Policy.setUp(self)
        self.ctx["maintenance"] = lambda: True
        self.ctx["ai"] = lambda task, p: ai22.invoke(task, p, self.ctx)
        self.now = int(time.time())
        self.rows = []
        self.db = self.enterContext(music22.database(self.ctx))
        self.enterContext(patch("music_metadata.stage", return_value=self.ctx["root"]))
        for i, k in enumerate(["a" * 32, "b" * 32]):
            folder = self.ctx["root"] / k
            folder.mkdir()
            path = folder / "source.flac"
            path.write_bytes(b"copy")
            row = dict(
                id=k,
                created=i,
                status="inspected",
                ext=".flac",
                hash=music_metadata.sha256_file(path),
                name="Demo",
                bytes=4,
                size=4,
            )
            self.rows.append((path, row))
            music_metadata.store(self.db, row)

    def enable(self, mode="trash", limit=2):
        fields = ["metadata", "diagnosis"]
        target = self.profile(fields=fields)
        self.task(target, "music.discard", fields=fields)
        self.model.return_value = (
            json.dumps(dict(confidence=1, reason="Identische Kopie", candidate_id="c1")),
            42,
            18,
        )
        return self.call(
            "discard",
            revision=0,
            mode=mode,
            confirmation=discard24.PERMISSION[mode],
            interval=15,
            limit=limit,
        )

    def tick(self, n=0):
        discard24.tick(self.db, self.ctx, self.now + n)

    def test_default_and_double_confirmation(self):
        self.assertEqual(self.call()["discard"]["mode"], "off")
        self.tick()
        self.model.assert_not_called()
        for p in (
            dict(mode="purge", confirmation="PAPIERKORB"),
            dict(mode="trash", confirmation="PAPIERKORB"),
        ):
            with self.assertRaises(ValueError):
                self.call("discard", revision=0, **p)
        self.assertTrue(all(path.exists() for path, _ in self.rows))

    def test_real_model_policy_reversible_and_quota(self):
        self.assertTrue(self.enable("purge", 1)["ready"])
        self.tick()
        entry = self.db.get("trash23:" + "b" * 32)
        self.assertTrue(entry, self.call()["discard"])
        self.assertTrue(self.rows[1][0].exists())
        self.assertTrue(self.db.get("audio-entry:" + "a" * 32))
        entry["until23"] = self.now - 1
        self.db.put("trash23:" + "b" * 32, entry)
        self.tick(1000)
        self.assertTrue(self.rows[1][0].exists())
        self.tick(90000)
        self.assertFalse(self.rows[1][0].exists())
        self.assertTrue(self.rows[0][0].exists())

    def test_trash_only_never_purges(self):
        self.enable()
        self.tick()
        self.tick(100 * 86400)
        self.assertTrue(self.db.get("trash23:" + "b" * 32))
        self.assertTrue(self.rows[1][0].exists())

    def test_revoke_while_waiting(self):
        self.enable()

        def answer(task, p):
            self.call("discard", mode="off", revision=1)
            return dict(ok=True, mode="auto", candidate_id=p["candidates"][0]["id"], confidence=1)

        self.ctx["ai"] = answer
        self.tick()
        self.assertTrue(self.db.get("audio-entry:" + "b" * 32))

    def test_file_change_after_model(self):
        self.enable()

        def change(task, p):
            self.rows[0][0].write_bytes(b"edit")
            return dict(ok=True, mode="auto", candidate_id=p["candidates"][0]["id"], confidence=1)

        self.ctx["ai"] = change
        with self.assertRaises(ValueError):
            self.tick()
        self.assertTrue(self.db.get("audio-entry:" + "b" * 32))

    def test_model_switch_and_links_block(self):
        self.enable()
        self.rows[1][0].with_name("extra.flac").hardlink_to(self.rows[1][0])
        self.tick()
        self.model.assert_not_called()
        self.task(
            self.profile("other", fields=["metadata", "diagnosis"]),
            "music.discard",
            fields=["metadata", "diagnosis"],
        )
        self.assertTrue(self.call()["discard"]["stale"])


class Actions(unittest.TestCase):
    setUp = test_arr23.Engine.setUp
    call = test_arr23.Engine.call
    stub = test_arr23.Engine.stub
    install = test_arr23.Engine.install

    def test_one_hour_retry_window(self):
        now = [5000]
        self.ops.clock = lambda: now[0]
        submit = lambda: self.ops.submit(
            "music22", "webhook", dict(eventType="ImportFailure", downloadId="x")
        )
        original = submit()
        now[0] += 3599
        self.assertEqual(original, submit())
        now[0] += 1
        self.assertNotEqual(original, submit())

    def test_yaml_previews_preserve_secret(self):
        self.stub()
        self.install()
        text = self.call("yaml", revision=2)["yaml"]
        self.assertNotIn(self.cfg["credential"], text)
        for invalid in [
            text + "bad: [",
            text + "profiles: []",
            text.replace("lidarr", "sonarr"),
            text + "other: &a [*a]",
        ]:
            with self.assertRaises(ValueError):
                self.call("validateYaml", revision=2, yaml=invalid)
        preview = self.call("validateYaml", revision=2, yaml=text)
        with self.assertRaises(ValueError):
            self.call("applyYaml", revision=2, agree=True, proof=preview["proof"], yaml=text + "\n")
        saved = self.call("applyYaml", revision=2, agree=True, proof=preview["proof"], yaml=text)
        self.assertTrue(saved["profiles"][0]["credential"])
        self.assertEqual(self.cfg["credential"], self.ops.get(arr23.CONFIG)["services"]["lidarr"]["api_key"])

    def test_management_worker_contract(self):
        import media_api24
        from admin_web import WebError

        self.stub()
        self.install()

        def direct(peer, action, data):
            self.assertEqual(peer, "ai22")
            return dict(state="done", result=ai22.handle(action, data, self.ctx))

        with (
            patch.object(self.ops, "submit", side_effect=direct),
            patch.object(self.ops, "poll", side_effect=lambda d: d),
        ):
            _, items, etag = media_api24.dispatch(self.ops, "GET", "app", {}, {})
            self.assertEqual(items[0]["type"], "lidarr")
            self.assertNotIn(self.cfg["credential"], str(items))
            with self.assertRaises(WebError):
                media_api24.dispatch(self.ops, "PUT", "app/lidarr", {}, items[0])
            with self.assertRaises(ValueError):
                media_api24.dispatch(
                    self.ops, "PUT", "app/lidarr", {}, dict(items[0], destructive=True), etag
                )
            code, updated, new = media_api24.dispatch(
                self.ops, "PUT", "app/lidarr", {}, dict(items[0], timeoutMs=2222), etag
            )
            self.assertEqual((code, updated["timeoutMs"]), (200, 2222))
            self.assertNotEqual(etag, new)
            _, tokens, version = media_api24.dispatch(self.ops, "GET", "token", {}, {})
            self.assertFalse(tokens)
            code, created, _ = media_api24.dispatch(
                self.ops,
                "POST",
                "token",
                {},
                dict(name="stat", tier="read", allowed=["module_status"], expiry="30"),
                version,
            )
            self.assertEqual(code, 201)
            _,saved,version=media_api24.dispatch(self.ops,"GET","token",{}, {})
            self.assertEqual(saved,[{k:v for k,v in created.items() if k!='token'}])
            self.assertNotIn(created["token"], str(saved))
            media_api24.dispatch(self.ops,"DELETE","token/STAT",{}, {},version)
            self.assertFalse(media_api24.dispatch(self.ops,"GET","token",{}, {})[1])
            self.assertEqual(media_api24.dispatch(self.ops,"GET","settings/imdb",{}, {})[1],
                dict(ingestedAt=None,enabled=False,ratings=0,titles=0))
            _,_,revision=media_api24.dispatch(self.ops,"GET","app",{}, {})
            details=dict(type='radarr',apiKey='secret-one',url='http://127.0.0.1:7778')
            _,_,rev1=media_api24.dispatch(self.ops,'POST','app',{},details,revision)
            details.update(name='vip',renameExistingTo='other',url='http://127.0.0.1:7779',apiKey='secret-two')
            result,_,rev2=media_api24.dispatch(self.ops,'POST','app',{},details,rev1)
            self.assertEqual(result,201)
            items=media_api24.dispatch(self.ops,"GET","app",{}, {})[1]
            self.assertEqual([app['id'] for app in items],['lidarr','radarr/other','radarr/vip'])
            self.assertNotIn('secret-',str(items))
            self.assertEqual(media_api24.dispatch(self.ops,'DELETE','app/radarr/vip',{}, {},rev2)[1],{})

    def test_link_checks_matching_profile_and_epoch(self):
        import care24

        self.stub()
        cfg = dict(
            id="music",
            service="lidarr",
            url=self.cfg["url"],
            secret=self.ctx["seal"]("private-key-1234567"),
            dry=False,
            epoch="b",
            enabled=True,
            name="Lidarr",
            retention=30,
        )
        with music22.database(self.ctx) as db:
            db.put(care24.PROFILES, dict(music=cfg))
            db.put(
                care24.LOG,
                [dict(epoch=x, profile=cfg["id"], at=int(time.time()), title=x) for x in ("a", "b")],
            )
        entry = arr23._sources(self.ctx)["queue/music"]
        self.call("connect", revision=0, source="queue/music", signature=entry["signature"])
        config = arr23._resolve(self.ctx, self.ops.get(arr23.CONFIG))
        value = arr23._queue_context(self.ctx, config, dict(service="lidarr"), "get_history")
        self.assertEqual([x["title"] for x in value[0]["events"]], ["b"])
        self.assertFalse(arr23._queue_context(self.ctx, config, dict(service="sonarr"), "get_history"))
        with music22.database(self.ctx) as db:
            db.put(care24.PROFILES, dict(music=dict(cfg, epoch="c")))
        self.assertFalse(arr23._queue_context(self.ctx, config, {}, "get_history"))

    def test_logging_archive_retention_and_reset(self):
        import care24_logs as logs

        with music22.database(self.ctx) as db:
            active = logs.handle(db, "logging", {})
            self.assertFalse(active["active"])
            now = int(time.time())
            config = dict(
                logs.DEFAULT,
                active=True,
                confirm=True,
                revision=active["revision"],
                hours=1,
                archive=True,
                age=2,
                retained=1,
                files=1,
                level="error",
            )
            logs.handle(db, "logging_save", config)
            for h in (3, 2, 1, 0):
                logs.append(db, dict(profile="demo", at=now - h * 3600, dry=True, level="error"))
            logs.append(db, dict(profile="demo", at=now, dry=True, level="info"))
            result = logs.handle(db, "logging", {})
            self.assertEqual(len(result["rows"]), 2)
            self.assertTrue(result["rows"][1]["archived"])
            body = logs.handle(db, "logging_read", dict(segment=result["rows"][0]["id"]))["text"]
            self.assertEqual(json.loads(body)["level"], "error")
            logs.forget(db, "demo", False)
            self.assertEqual(len(logs.handle(db, "logging", {})["rows"]), 2)
            logs.forget(db, "demo", True)
            self.assertEqual(logs.handle(db, "logging", {})["rows"], [])

    def test_statistics_dry_run_and_buckets(self):
        import care24_stats as stats

        # A rolling 720 hours ending on a 31st may fit in a single UTC month.
        self.ops.clock = lambda: 1768478400  # 2026-01-15 12:00 UTC, crosses the year boundary
        now = int(self.ops.clock())
        with music22.database(self.ctx) as db:
            db.put(
                "care24.log",
                [
                    dict(at=now - k * 100, dry=k == 2, event=event, level="info")
                    for k, event in enumerate(["search", "stall", "remove"])
                ],
            )
        self.assertEqual(stats.summarize(self.ops, {})["events"]["total"], 2)
        self.assertEqual(stats.summarize(self.ops, {"includeDryRun": "true"})["removals"]["total"], 1)
        for bucket in ["hour", "day", "week", "month"]:
            rows = stats.summarize(self.ops, dict(hours=720, bucket=bucket, metric="strikesIssued"), True)
            self.assertEqual(sum(r["count"] for r in rows), 1)
            self.assertGreater(len(rows), 1)

    def test_scoped_oauth_and_transport(self):
        from email.message import Message

        h = Message()
        h["Host"] = "localhost"
        h["X-Forwarded-Host"] = "books.example"
        policy = mcp_access24.transport(dict(hosts="books.example", proxies="127.0.0.1"))
        self.assertTrue(mcp_access24.allowed(h, "127.0.0.1", policy))
        self.assertFalse(mcp_access24.allowed(h, "10.0.0.2", policy))
        config = dict(
            name="Account",
            issuer="https://auth.example",
            jwks_uri="https://auth.example/key",
            client="desktop",
            subject="owner",
            scope="read",
            audience="books",
            allowed=["module_status"],
            enabled=True,
        )
        with self.assertRaises(ai22.AIError):
            mcp22.handle("oauth", dict(config, jwks_uri="https://other.example/keys"), self.ctx)
        mcp22.handle("oauth", config, self.ctx)
        mcp22.handle("configure", dict(revision=1, external=True), self.ctx)
        with patch("mcp_access24.subprocess.run") as run:
            run.return_value.stdout = b'{"ok":true,"expires":2200000000}'
            account = mcp_access24.verify(self.ctx, "abc.def.ghi")
            self.assertEqual(account["allowed"], ["module_status"])
            self.assertFalse(account["actions"])
            run.return_value.stdout = b'{"ok":false}'
            self.assertIsNone(mcp_access24.verify(self.ctx, "abc.def.ghi"))

    def test_stdio_read_only(self):
        token = mcp22.handle(
            "add",
            dict(
                name="Desktop",
                allowed=["module_status"],
                days=3,
                allow_once=True,
                actions=["delete_media"],
                deletion=True,
                confirm_delete="LÖSCHEN",
            ),
            self.ctx,
        )["token"]
        mcp22.handle("configure", dict(revision=1, external=True), self.ctx)
        req = io.BytesIO(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n')
        out = io.BytesIO()
        self.assertEqual(0, mcp_stdio24.serve(self.ctx, token, req, out))
        self.assertEqual(
            ["module_status"], [t["name"] for t in json.loads(out.getvalue())["result"]["tools"]]
        )

    def approve(self):
        self.stub()
        self.install()
        settings = dict(name="AI", allowed=[], actions=["trigger_scan"], days=3, allow_once=True)
        token = mcp22.handle("add", settings, self.ctx)["token"]
        mcp22.handle("configure", dict(revision=1, external=True), self.ctx)
        account = mcp22.authenticate(token, self.ctx)
        preview = self.call("preview", revision=2, **self.args)
        d = dict(**self.args, revision=2, agree=True, ticket=preview["ticket"], account="AI", target="lidarr")
        with self.assertRaises(ValueError):
            self.call("delegate", **dict(d, target="wrong"))
        self.call("delegate", **d)
        return account, {"approval": once.granted(self.ctx, account)["id"]}

    def test_only_one_specific_action(self):
        account, args = self.approve()
        with self.assertRaises(ai22.AIError):
            once.execute(self.ctx, account, dict(args, other=True))
        self.assertTrue(once.execute(self.ctx, account, args)["applied"])
        changes = self.call("audit", query=dict(filter="MCP · AI"))["records"]
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[1]["arguments"]["values"], self.args["args"])
        self.assertEqual(changes[0]["attempt"], changes[1]["attempt"])
        self.assertNotIn(self.cfg["credential"], str(changes))
        with self.assertRaises(ai22.AIError):
            once.execute(self.ctx, account, args)

    def test_filtered_ring_and_audit(self):
        import arr_journal24

        self.stub()
        self.install()
        arr23._record(self.ops, "get_queue", "Gelesen", service="lidarr")
        arr23._record(self.ops, "get_history", "Fehler", level="error", service="lidarr")
        items = self.call("logs", query=dict(app="lidarr", level="warn"))["records"]
        self.assertEqual(len(items), 1)
        self.assertEqual(self.call("logs", query=dict(afterId=items[0]["id"]))["records"], [])
        for change in (dict(app="unknown"), dict(limit=0), dict(level="nix")):
            with self.assertRaises(ValueError):
                self.call("logs", query=change)
        clean = arr_journal24.parameters(
            dict(token="hidden", path="/home", field=self.cfg["credential"]),
            self.ops.get(arr23.CONFIG)["services"],
        )
        self.assertEqual(clean["values"], {"field": "[entfernt]"})

    def test_reset_mcp_revokes_ticket(self):
        account, args = self.approve()
        mcp22.handle("configure", dict(revision=2, external=False), self.ctx)
        mcp22.handle("configure", dict(revision=3, external=True), self.ctx)
        with self.assertRaises(ai22.AIError):
            once.execute(self.ctx, account, args)

    def test_delete_is_a_separate_grant(self):
        base = dict(
            days=2, actions=["delete_media"], deletion=True, allow_once=True, confirm_delete="LÖSCHEN"
        )
        for change in (dict(days=0), dict(allow_once=False), dict(deletion=False), dict(confirm_delete="")):
            with self.assertRaises(ai22.AIError):
                once.privileges(dict(base, **change))
        account = once.privileges(base)
        self.assertTrue(once.eligible(account, "delete_media"))
        self.assertFalse(once.eligible(account, "delete_episode_files"))
        self.assertFalse(once.eligible(dict(account, expires=1), "delete_media"))

    def test_secrets_are_bound(self):
        self.stub()
        with patch.dict(os.environ, BA_MEDIA_TEST="key-must-stay-hidden"):
            response = self.call("save", **dict(self.cfg, source24="env:TEST", credential=""))
            cfg = self.ops.get(arr23.CONFIG)
            self.assertNotIn(os.environ["BA_MEDIA_TEST"], str([response, cfg]))
            self.assertIn(os.environ["BA_MEDIA_TEST"], str(arr23._resolve(self.ctx, cfg)))
            os.environ["BA_MEDIA_TEST"] = "changed"
            with self.assertRaises(ValueError):
                arr23._resolve(self.ctx, cfg)

    @unittest.skipUnless(os.getenv("BA_TEST_ARR"), "Original engine")
    def test_persistent_archive(self):
        self.install()
        self.call("save", **dict(self.cfg, level="read", revision=2, kind="jellyfin"))
        self.call("prefs", revision=3, history=True, ratings=True, cards=True, days=5, hook_key="a" * 32)
        account = {"name": "viewer", "allowed": ["arr.get_library.v4"]}
        answer = mcp22.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": arr23.CARD_URI}},
            account,
            self.ctx,
        )
        self.assertEqual(answer["result"]["contents"][0]["mimeType"], "text/html;profile=mcp-app")
        lid = dict(
            eventType="Grab", artist=dict(id=14, name="Synthetic"), release=dict(title="Private.release")
        )
        self.assertTrue(self.call("hook", revision=4, service="lidarr", event=lid)["value"]["stored"])
        data = dict(
            NotificationType="PlaybackStop",
            ItemType="Movie",
            ItemId="a" * 32,
            UserId="b" * 32,
            Name="Film",
            PlayedToCompletion="true",
        )
        self.assertTrue(self.call("hook", revision=4, service="jellyfin", event=data)["value"]["stored"])
        archive = self.call("archive", revision=4)["value"]
        self.assertEqual(archive["services"]["lidarr"], 1)
        self.assertNotIn("Private.release", str(archive))
        self.assertIn("ratings", archive)
        self.call("save", **dict(self.cfg, revision=4, credential="other-key-only-4567"))
        self.assertEqual(self.call("archive", revision=5)["value"]["services"], {})
        self.call("prefs", revision=5, history=False)
        with self.assertRaises(ValueError):
            self.call("hook", revision=6, service="lidarr", event=lid)


class Account(unittest.TestCase):
    setUp = test_admin_web.WebTests.setUp
    tearDown = test_admin_web.WebTests.tearDown
    bootstrap = test_admin_web.WebTests.bootstrap
    request = test_admin_web.WebTests.request

    def test_ready_detailed(self):
        from operations22 import Operations, MODULES
        from cryptography.fernet import Fernet

        ops = self.server.operations = Operations(self.root, Fernet.generate_key())
        self.assertEqual(self.request("GET", "/health/ready")[0], 503)
        self.assertEqual(self.request("GET", "/health/detailed")[0], 401)
        pids = {k: i + 1 for i, k in enumerate(MODULES)}
        ops.put("processes", dict(at=ops.clock(), live=["sync", "web", *MODULES], pids=pids))
        for name, pid in pids.items():
            ops.put("heartbeat." + name, dict(at=ops.clock(), pid=pid))
        with patch.dict(os.environ, BA_HEALTH_FREE_MIB="1", BA_STATS_API_KEY="s" * 32):
            self.assertEqual(self.request("GET", "/health/ready")[0], 200)
            code, body = self.request("GET", "/health/detailed", extra=[("X-Api-Key", "s" * 32)])[:2]
            self.assertEqual(code, 200)
            self.assertIn("connections", json.loads(body)["entries"])
            ops.put("heartbeat.music22", dict(at=ops.clock() - 901, pid=pids["music22"]))
            self.assertEqual(self.request("GET", "/health/ready")[0], 503)

    def test_bootstrap_no_overwrite(self):
        name = self.root / "pw"
        name.write_text("fixture-password-123")
        name.chmod(0o600)
        with patch.dict(os.environ, BA_BOOTSTRAP_USERNAME="tester", BA_BOOTSTRAP_PASSWORD_FILE=str(name)):
            auth = test_admin_web.web.Auth(self.root)
            self.assertTrue(auth.initialized)
            self.assertFalse(auth.sessions)
            name.write_text("not-accepted")
            self.assertEqual(test_admin_web.web.Auth(self.root).record, auth.record)

    def test_arr_event_keys(self):
        import base64
        from operations22 import Operations
        from cryptography.fernet import Fernet

        ops = self.server.operations = Operations(self.root, Fernet.generate_key())
        key = "c" * 32
        prefs = arr_archive24.config(dict(history=True, hook_key=key), {})
        ops.put(
            arr23.CONFIG,
            dict(enabled=True, prefs=prefs, services=dict(lidarr={"url": "http://example.test"}), revision=1),
        )

        def hook(value):
            return self.request(
                "POST",
                "/api/media-events/lidarr",
                dict(eventType="Test"),
                origin=False,
                csrf=False,
                extra=[("Authorization", value)],
            )[0]

        self.assertEqual(hook("Basic !!"), 403)
        self.assertEqual(hook("Bearer " + key), 200)
        self.assertEqual(hook("Basic " + base64.b64encode(("books:" + key).encode()).decode()), 200)
        self.assertEqual(hook("Basic " + base64.b64encode(("admin:" + key).encode()).decode()), 403)

    def test_readonly_stats_key(self):
        from operations22 import Operations
        from cryptography.fernet import Fernet

        self.server.operations = Operations(self.root, Fernet.generate_key())
        self.bootstrap()
        p = dict(action="access", role="stats", change="rotate", password="valid-password-long", confirm=True)

        def issue():
            return json.loads(self.request("POST", "/api/account", p)[1])["key"]

        key = issue()

        def get(url):
            jar = self.jar
            self.jar = {}
            try:
                return self.request("GET", url, extra=[("X-Api-Key", key)])[0]
            finally:
                self.jar = jar

        self.assertEqual(get("/api/v2/stats?includeDryRun=true"), 200)
        self.assertEqual(get("/api/v1/app"), 403)
        self.assertEqual(get("/api/v2/stats/timeline?bucket=hour&hours=3"), 200)
        self.assertEqual(get("/api/v2/stats?hours=10&hours=20"), 400)
        issue()
        self.assertEqual(get("/api/v2/stats"), 401)

    def test_enrol_login_recovery_rotate_disable(self):
        import admin_web

        self.bootstrap()
        pw = "valid-password-long"

        def action(name, **kw):
            code, body, _ = self.request("POST", "/api/account", dict(action=name, password=pw, **kw))
            self.assertEqual(code, 200, body)
            return json.loads(body)

        seed = action("enrol")["secret"]
        self.assertNotIn(seed, self.auth.credentials.read_text())
        totp = TOTP(base64.b32decode(seed), 6, SHA1(), 30)
        code = totp.generate(self.clock[0]).decode()
        codes = action("confirm", code=code)["codes"]
        self.assertNotIn(codes[0], self.auth.credentials.read_text())
        self.request("POST", "/api/logout", {})
        self.auth = self.server.auth = admin_web.Auth(self.root, clock=lambda: self.clock[0])
        self.request("GET", "/api/session")

        def login(code):
            return self.request("POST", "/api/login", dict(username="Testuser", password=pw, code=code))[0]

        self.assertEqual(login(code), 401)
        self.assertEqual(login(""), 401)
        self.assertEqual(login(codes[0]), 200)
        self.assertEqual(action("state")["remaining"], 9)
        self.clock[0] += 30
        fresh = action("rotate", code=totp.generate(self.clock[0]).decode())["codes"]
        self.assertNotEqual(codes, fresh)
        self.assertEqual(login(codes[1]), 401)
        action("disable", code=fresh[1], confirm=True)
        self.assertFalse(action("state")["enabled"])
        action("credentials", new="new-password-123", confirmation="new-password-123", username="Newname")
        self.assertEqual(login(""), 401)
        self.assertEqual(
            self.request("POST", "/api/login", dict(username="Newname", password="new-password-123"))[0], 200
        )
