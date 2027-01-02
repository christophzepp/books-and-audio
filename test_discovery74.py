"""Offline central discovery fixtures. No actual host service or external network."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import discovery74 as d
import inventory31
from admin_store import AdminStore
from operations22 import Operations


class Discovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = Fernet.generate_key()
        (self.root / "key").write_bytes(key)
        self.store = AdminStore(self.root, self.root / "key")
        self.ops = Operations(self.root / "runtime", key)
        self.enterContext(patch.object(inventory31, "ROOT", self.root))
        self.enterContext(patch.dict(os.environ, {k: "" for k in d.ENV_ORIGINS} | {"BA_SERVER67_CHECKS": "{}"}))
        self.dns = self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError))
        self.connect = self.enterContext(patch("socket.create_connection", side_effect=AssertionError))
        self.host = self.enterContext(patch("maintenance22.host", return_value={}))
        self.resolver = self.enterContext(patch.object(inventory31, "_docker_dns", side_effect=AssertionError))
        self.core()

    def test_directions_in_the_overview_do_not_leak_collection_names(self):
        accounts = dict(left=dict(kind="icloud"), right=dict(kind="caldav"))
        pair = dict(a="left", b="right", service="calendar", reviewed=True, schedule="sync",
                    collections=[["name", "PRIVATE-A", "PRIVATE-B", "b_to_a", "ask"]])
        self.ops.put("dav26.config", dict(accounts=accounts, pairs=dict(example=pair)))
        with sqlite3.connect(self.ops.root / "series22.sqlite") as db:
            db.execute("CREATE TABLE meta (key,value)")
            db.execute("INSERT INTO meta VALUES (?,?)", ("catalog57.state",
                       json.dumps(dict(config=dict(leader="listenarr", targets=["chaptarr"])))))
        data = d.public(self.store, self.ops)
        self.assertIn(dict(left="listenarr", right="chaptarr", mode="catalog", ready=False), data["edges"])
        self.assertIn(dict(left="DAV B", right="iCloud A", mode="calendar", ready=True, both=False), data["edges"])
        self.assertNotIn("PRIVATE", json.dumps(data))

    def tearDown(self):
        self.dns.assert_not_called()
        self.connect.assert_not_called()
        self.resolver.assert_not_called()

    def core(self, *profiles):
        self.store.publish({}, dict(profiles=[
            dict(kind=k, id=ident, settings=dict(url=url, username="PRIVATE")) for k, ident, url in profiles
        ]))

    def inventory(self, *rows, rules=()):
        self.ops.put(inventory31.PASSIVE, dict(
            records=list(rows), networks=["172.20.0.0/16", "fd01::/64"],
            rules=list(rules), source="file",
        ))

    def read(self, refresh=False):
        result = d.handle("refresh", {}, self.store, self.ops) if refresh else d.public(self.store, self.ops)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(len(result["candidates"]), len({r["id"] for r in result["candidates"]}))
        return result

    def rows(self, refresh=False):
        return self.read(refresh)["candidates"]

    def music(self, **data):
        db = sqlite3.connect(self.ops.root / "music.sqlite")
        try:
            db.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
            db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                           [(k, json.dumps(v)) for k, v in data.items()])
            db.commit()
        finally:
            db.close()

    def test_scoped_mounts_filtered_docker_dnssd_and_manual_rules(self):
        self.ops.put(inventory31.KEY, dict(enabled=True, network="172.20.0.0/16", sources=["docker", "dnssd"]))
        (self.root / "docker.json").write_text(json.dumps([{"Containers": {
            "one": dict(Name="reader", DNSNames=["audiobookshelf"], IPv4Address="172.20.3.8/16",
                        Password="PRIVATE"),
            "two": dict(Name="bookorbit", IPv4Address="172.21.1.1/16"),
            "three": dict(Name="rpodder", IPv4Address="169.254.169.254/16"),
            "four": dict(Name="sonarr", IPv4Address="172.20.1.8/16"),
        }}]))
        (self.root / "dnssd.json").write_text(json.dumps([
            dict(service="_ollama._tcp.local", tls=True, address="172.20.3.9", port=9191),
        ]))
        self.inventory(dict(name="shelf", address="fd01::8"), rules=[
            dict(name="shelf", target="sonarr", port=7777, tls=True),
            dict(name="sonarr", target="ignore", port=None, tls=False),
        ])
        rows = {r["kind"]: r for r in self.rows()}
        self.assertEqual(set(rows), {"audiobookshelf", "ollama", "sonarr"})
        self.assertEqual(rows["audiobookshelf"]["url"], "http://172.20.3.8")
        self.assertEqual(rows["ollama"]["url"], "https://172.20.3.9:9191")
        self.assertEqual(rows["sonarr"]["url"], "https://[fd01::8]:7777")
        self.assertTrue(all(r["actionable"] for r in rows.values()))
        self.host.assert_not_called()

    def test_duplicate_changed_network_incomplete_and_conflict(self):
        self.core(("jellyfin", "a", "http://172.20.1.5:8096"),
                  ("jellyfin", "b", "http://172.20.1.5:8096"),
                  ("pinepods", "c", "http://172.20.1.1:8040"),
                  ("bookorbit", "d", "https://192.168.10.3:8000"))
        self.inventory(
            dict(name="jellyfin", address="172.20.1.5"),
            dict(name="pinepods", address="172.20.1.2"),
            dict(name="bookorbit", address="172.20.0.3"),
            dict(name="sonarr-radarr", address="172.20.1.9"),
            dict(name="postgres", address="172.20.1.11"),
        )
        rows = {r["status"]: r for r in self.rows()}
        self.assertEqual(rows["duplicate"]["profileIds"], ["a", "b"])
        self.assertEqual(rows["changed"]["alternatives"], ["http://172.20.1.1:8040"])
        self.assertEqual(rows["other_network"]["kind"], "bookorbit")
        self.assertEqual(rows["conflict"]["aliases"], ["sonarr-radarr"])
        self.assertEqual(rows["incomplete"]["kind"], "postgres")
        self.assertTrue(all(not r["actionable"] for r in rows.values()))

    def test_known_alias_cached_dns_and_host_only_after_refresh(self):
        self.ops.put("arr23.config", {"services": {"sonarr": [
            dict(name="studio", url="https://shows:9898/base", api_key="PRIVATE")]}})
        self.ops.put(inventory31.KEY, dict(enabled=True, network="172.20.0.0/16", sources=["docker_dns"],
                     checked=int(time.time()), candidates=[
                         dict(kind="sonarr", aliases=["shows"], url="https://172.20.1.3:9898"),
                         dict(kind="plex", aliases=["plex"], url="http://203.0.113.1:32400"),
                     ]))
        before = self.rows()
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]["status"], "configured")
        self.assertEqual(before[0]["profileIds"], ["sonarr/studio"])
        self.host.assert_not_called()
        self.host.return_value = {"containers": ["stack/ollama", "stack/ntfy", "bad/https://PRIVATE/"],
                                  "logs": ["PRIVATE"]}
        refreshed = self.rows(True)
        self.host.assert_called_once_with({"op": "status"})
        self.assertEqual({r["kind"] for r in refreshed}, {"sonarr", "ollama", "ntfy"})
        self.assertEqual(refreshed, self.rows())
        self.host.return_value = {}
        self.assertEqual(self.rows(True), before)

    def test_existing_profiles_opaque_endpoints_and_dependencies(self):
        self.core(("ntfy", "ntfy-default", "https://push.example/PRIVATE"))
        self.ops.put("ntfy35.config", dict(config=dict(url="https://push.example", token="PRIVATE", watches=[
            dict(kind="https", id="check", target="https://PRIVATE.invalid/PRIVATE")
        ])))
        self.ops.put("schedule", dict(reports=dict(channels=[
            dict(id="app", kind="discord", endpoint="https://PRIVATE.invalid/api/webhooks/PRIVATE",
                 options={"token": "PRIVATE"}), dict(id="relay", kind="email", endpoint="PRIVATE")
        ])))
        self.ops.put("dav26.config", dict(accounts={
            "one": dict(kind="caldav", cal_url="https://PRIVATE.invalid/remote.php/dav", password="PRIVATE"),
            "two": dict(kind="google", refresh_token="PRIVATE"),
        }))
        with self.store.db() as db:
            db.execute("INSERT INTO settings VALUES (?,?)", ("podcast27.rpodder",
                       self.store.encode(dict(url="https://pod.example/PRIVATE", secret="PRIVATE"))))
        for name, table, columns, rows in (
            ("ai22", "config", "name,data", [("profile:demo", json.dumps(dict(
                provider="Ollama", url="http://ollama:11434/PRIVATE", secret="PRIVATE")))]),
            ("music", "meta", "k,v", [("discovery", json.dumps({"qdrant": dict(
                url="http://qdrant:6333", secret="PRIVATE")}))]),
            ("series22", "meta", "key,value", [("catalog57.links", json.dumps({
                "listenarr": self.ops.encode(dict(url="http://listenarr:4545", key="PRIVATE")).decode()}))]),
            ("care22", "profiles", "service,payload", [("radarr", self.ops.encode(
                json.dumps(dict(url="http://radarr:7878", key="PRIVATE"))).decode())]),
        ):
            db = sqlite3.connect(self.ops.root / (name+".sqlite"))
            db.execute(f"CREATE TABLE {table} ({columns})")
            db.executemany(f"INSERT INTO {table} VALUES (?,?)", rows)
            db.commit()
            db.close()
        rows = {r["kind"]: r for r in self.rows()}
        self.assertEqual(set(rows), {"ntfy", "https", "discord", "email", "nextcloud", "google",
                                     "rpodder", "ollama", "qdrant", "listenarr", "radarr"})
        self.assertEqual(rows["ntfy"]["profileIds"], ["ntfy-default", "ntfy35:server"])
        self.assertEqual(rows["ollama"]["url"], "http://ollama:11434")
        self.assertEqual(rows["google"]["url"], "")
        self.assertEqual(rows["discord"]["url"], "")
        self.assertTrue(all(r["status"] == "configured" for r in rows.values()))

    def test_status_only_and_stale_docker_snapshot(self):
        self.ops.put("ntfy35.config", dict(config=dict(mode="observe", categories=[dict(id="system", enabled=True)],
                     watches=[dict(id="stack", kind="docker", minutes=1, category="system", enabled=True)])))
        self.ops.put("ntfy35.images.stack", dict(at=int(time.time())-3000, containers={"media": "running"},
                     rows=[dict(name="media", target="registry/ollama", api_key="PRIVATE")]))
        result = self.rows()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "ollama")
        self.assertEqual(result[0]["status"], "incomplete")
        self.assertFalse(result[0]["actionable"])

    def test_no_targets_accepted_missing_files_or_broken_databases_isolated(self):
        self.core(("jellyfin", "jellyfin-default", "https://PRIVATE@bad.example"),
                  ("ntfy", "ntfy-default", "https://push.example/topic/PRIVATE"))
        self.ops.put(inventory31.KEY, dict(enabled=True, network="10.0.0.0/8", sources=["docker", "dnssd"]))
        (self.root / "docker.json").symlink_to(self.root / "key")
        (self.root / "dnssd.json").write_text("PRIVATE")
        (self.ops.root / "ai22.sqlite").write_bytes(b"PRIVATE")
        data = self.read()
        self.assertEqual([r["kind"] for r in data["candidates"]], ["ntfy"])
        self.assertTrue({"ai22", "docker", "dnssd"} <= {s["id"] for s in data["sources"]
                                                          if s["status"] == "unavailable"})
        self.assertFalse((self.ops.root / "music.sqlite").exists())
        for action, payload in (("refresh", dict(url="PRIVATE")), ("connect", {})):
            with self.assertRaises(ValueError):
                d.handle(action, payload, self.store, self.ops)
        self.host.assert_not_called()

    def test_grouped_sources_and_bounded_output(self):
        self.inventory(dict(name="ntfy", address="172.20.3.2"), dict(name="gotify", address="172.20.2.3"))
        self.ops.put(inventory31.KEY, dict(enabled=True, network="172.20.0.0/16", sources=["docker_dns"],
                     checked=int(time.time()), candidates=[dict(kind="ntfy", url="http://172.20.3.2:80")]))
        data = self.read()
        row = next(r for r in data["candidates"] if r["kind"] == "ntfy")
        self.assertEqual(len(row["origins"]), 2)
        with patch.object(d, "LIMIT", 1):
            smaller = self.read()
            self.assertEqual(smaller["total"], 2)
            self.assertTrue(smaller["truncated"])
            self.assertEqual(len(smaller["candidates"]), 1)

    def test_clients_distinguish_proxy_paths_and_flag_conflicting_seed_limits(self):
        client = dict(kind="qbittorrent", url="HTTPS://MEDIA.EXAMPLE.:443/PRIVATE/",
                      user="PRIVATE", category="PRIVATE", secret="PRIVATE", seed_hours=12, seed_ratio=1)
        other = dict(client, url="https://media.example/PRIVATE-other", seed_hours=6)
        self.music(clients={"PRIVATE first": client, "PRIVATE second": other})
        data = self.read()
        self.assertEqual(data["conflicts"], [])
        self.assertEqual(data["candidates"][0]["status"], "configured")
        self.assertEqual(data["candidates"][0]["url"], "https://media.example")
        other["url"] = "https://media.example/PRIVATE"
        self.music(clients={"PRIVATE first": client, "PRIVATE second": other})
        data = self.read()
        self.assertEqual(data["candidates"][0]["status"], "duplicate")
        self.assertEqual(len(data["conflicts"]), 2)
        self.assertTrue(any("Seedziele" in i["message"] for i in data["conflicts"]))
        for field in ("user", "category"):
            self.music(clients={"PRIVATE first": client, "PRIVATE second": {**other, field: "separate"}})
            self.assertEqual(len(self.read()["conflicts"]), 1)

    def test_import_overlap_and_inconsistent_client_selection(self):
        watch = dict(enabled=True, kind="folder", folder="/PRIVATE/inbox/other")
        sab = dict(enabled=True, kind="sab", folder="/PRIVATE/inbox")
        extra = dict(enabled=True, kind="mixed", folder="/PRIVATE/inbox/other2")
        cfg = dict(enabled=True, client="PRIVATE", source="PRIVATE", category="music")
        self.music(config=cfg, inputs={"PRIVATE": extra}, monitor45=dict(profiles=[watch, sab]),
                   clients={"PRIVATE": dict(kind="sabnzbd", url="http://sab", category="music")})
        self.assertEqual(self.read()["conflicts"], [])
        cfg["category"] = "books"
        self.music(config=cfg, inputs={"PRIVATE": dict(extra, folder=watch["folder"]+"/")})
        issues = self.read()["conflicts"]
        self.assertEqual(len(issues), 2)
        self.assertTrue(all(i["kind"] == "lidarr" for i in issues))
        watch["enabled"] = False
        self.music(monitor45=dict(profiles=[watch, sab]))
        self.assertEqual(len(self.read()["conflicts"]), 1)
        self.music(config=dict(cfg, enabled=False))
        self.assertEqual(self.read()["conflicts"], [])

    def test_folder_namespaces_and_duplicate_book_categories(self):
        left = dict(active=True, paths=dict(worker="/PRIVATE/a", jf="/PRIVATE/j"))
        right = dict(active=True, paths=dict(worker="/PRIVATE/j", jf="/PRIVATE/a"))
        file = self.store.control / "folders-public.json"
        file.write_text(json.dumps(dict(rows=[left, right, dict(left, active=False)])))
        self.assertEqual(self.read()["conflicts"], [])
        right["paths"]["worker"] = "/PRIVATE/a/sub"
        file.write_text(json.dumps(dict(rows=[left, right])))
        self.assertEqual([x["kind"] for x in self.read()["conflicts"]], ["folders"])
        book = dict(enabled=True, category="PRIVATE", sab_enabled=True, sab_category="PRIVATE")
        self.ops.put("book30.config", dict(profiles=dict(listenarr=book, readarr=dict(book, enabled=False))))
        self.assertEqual(len(self.read()["conflicts"]), 1)
        self.ops.put("book30.config", dict(profiles=dict(listenarr=book, readarr=book)))
        self.assertEqual({i["kind"] for i in self.read()["conflicts"]}, {"folders", "sabnzbd", "tidarr"})

    def test_dav_only_overlapping_write_schedules(self):
        def pair(a, b, mode="sync", direction="a_to_b"):
            return dict(a=a, b=b, service="calendar", reviewed=True, schedule=mode,
                        collections=[["main", "PRIVATE-A", "PRIVATE-B", direction, "ask"]])

        one = pair("left", "right")
        for two in (pair("third", "right", "check"), pair("third", "right", "off"),
                    pair("third", "right", direction="b_to_a"), dict(one, reviewed=False)):
            self.ops.put("dav26.config", dict(pairs=dict(one=one, two=two)))
            self.assertEqual(self.read()["conflicts"], [])
        two = pair("third", "right", "append")
        self.ops.put("dav26.config", dict(pairs=dict(one=one, two=two)))
        self.assertEqual([x["kind"] for x in self.read()["conflicts"]], ["dav"])
        # A second account can refer to an identical remote collection with a different spelling.
        accounts = {k: dict(kind="caldav", found={"calendar": {"PRIVATE-B": {"url": url}}})
                    for k, url in [("right", "https://PRIVATE.example:443/a/"),
                                   ("fourth", "https://PRIVATE.example/a")]}
        self.ops.put("dav26.config", dict(accounts=accounts, pairs=dict(one=one, two=dict(two, b="fourth"))))
        self.assertEqual([x["kind"] for x in self.read()["conflicts"]], ["dav"])

    def test_reject_unsafe_addresses_even_on_local_networks(self):
        for url in ("http://[fd00:ec2::254]", "https://metadata.google.internal./p",
                    "http://0x7f000001", "https://0.0.0.0", "https://PRIVATE@server"):
            self.assertFalse(d._address(url))
        self.inventory(dict(name="sonarr", address="fd01::f"))
        self.assertEqual(self.rows()[0]["url"], "http://[fd01::f]:8989")

    def test_multiple_addresses_for_one_alias_are_not_auto_selected(self):
        self.inventory(dict(name="first", address="172.20.1.1", aliases=["sonarr"]),
                       dict(name="second", address="172.20.1.2", aliases=["sonarr"]))
        self.assertEqual([r["status"] for r in self.rows()], ["duplicate", "duplicate"])
        self.inventory(dict(name="first", address="172.20.1.1", aliases=["sonarr"]),
                       dict(name="first", address="fd01::3", aliases=["sonarr"]))
        self.assertEqual([r["status"] for r in self.rows()], ["new", "new"])
        self.ops.put(inventory31.PASSIVE, dict(source="docker", interval=60, checked=int(time.time())-600,
                     networks=["172.20.0.0/16"], records=[dict(name="sonarr", address="172.20.1.1")]))
        self.assertEqual(self.rows()[0]["status"], "incomplete")

    def test_renamed_service_and_dedicated_minuspod_profile(self):
        self.core(("jellyfin", "jf", "https://movies:9443/PRIVATE"))
        with self.store.db() as db:
            db.execute("INSERT INTO settings VALUES (?,?)", ("minusabs74", self.store.encode(
                dict(profile=dict(url="https://pod.example/PRIVATE", secret="PRIVATE")))))
        self.inventory(dict(name="movies", address="172.20.1.9"), dict(name="unrelated", address="172.20.1.10"))
        rows = {r["kind"]: r for r in self.rows()}
        self.assertEqual(set(rows), {"jellyfin", "minuspod"})
        self.assertEqual(rows["jellyfin"]["url"], "https://172.20.1.9:9443")
        self.assertEqual(rows["jellyfin"]["profileIds"], ["jf"])
        self.assertEqual(rows["minuspod"]["profileIds"], ["minusabs74:profile"])
        self.assertFalse(any(row["actionable"] for row in rows.values()))


if __name__ == "__main__":
    unittest.main()
