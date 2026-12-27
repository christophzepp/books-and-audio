"""Offline contract checks for the host snapshot and the in-app shadow comparison."""
import http.client
import io
import json
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

import lidarr29_probe as probe
from lidarr29_engine import indexer


KEYS = dict(tidarr_key="fixture-Ti+&/=", sab_key="fixture-Sa+&/=")
CAPS = (b'<caps><searching><music-search available="yes" searchEngine="raw"/>'
        b'<search available="yes" searchEngine="raw"/></searching></caps>')
EMPTY = b'<rss><channel/></rss>'


def slots(mode, *entries):
    return json.dumps({mode: {"slots": list(entries)}}).encode()


def private(source, mode):
    row = dict(nzo_id=source + "-test-id", category="music", status="Downloading",
               filename="PrivateQueueName", timeleft="1:02:03")
    if mode == "history":
        row.update(status="Completed", name="PrivateHistoryName", storage="/private/album")
    return row


class Comparison(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = time.time()
        self.ops = SimpleNamespace(root=root, clock=lambda: self.now)
        self.profile = {"revision": 8}
        self.secrets = KEYS.copy()
        folder = root / "lidarr29"
        folder.mkdir()
        self.ref = folder / "reference.json"
        self.pairs = folder / "probes.json"
        self.pairs.write_text(json.dumps([["Müller & Test", "PrivateTitle"]]))
        native = SimpleNamespace(parts=urlsplit("http://tidarr:8484"), key=KEYS["tidarr_key"])
        album = dict(id=45, artist={"name": "Müller & Test"}, title="PrivateTitle",
                     numberOfTracks=2, releaseDate="2025-03-01", audioQuality="LOSSLESS", type="ALBUM")
        original = indexer.catalog_feed([album], native)
        shadow = indexer.comparison_feed(original, native.key)
        self.assertIn(b"/download/", original)
        self.assertNotIn(b"/download/", shadow)
        self.xml = {(port, kind): data for port, data in ((8080, original), (8980, shadow))
                    for kind in ("music", "search")}
        self.xml.update({(8080, "caps"): CAPS, (8980, "caps"): CAPS})
        self.audio = {(s, m): slots(m, private(s, m)) for s in ("sab", "tidarr")
                      for m in ("queue", "history")}
        self.host_calls = []
        self.read_calls = []
        # A missing replacement can never fall through to a real socket or Docker invocation.
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Network forbidden")))
        self.enterContext(patch("subprocess.run", side_effect=self.host_read))
        self.enterContext(patch.object(probe, "read", side_effect=self.app_read))
        self.snapshot()

    def host_read(self, command, *, input, capture_output, timeout):
        self.assertEqual(command[:5], ["docker", "exec", "-i", "lidarr", "curl"])
        self.assertNotIn("--request", command)
        self.assertNotIn("-X", command)
        self.assertIn("--config", command)
        self.assertTrue(capture_output)
        self.assertGreater(timeout, 0)
        for key in KEYS.values():
            self.assertNotIn(key, " ".join(command))
        url = urlsplit(re.fullmatch(r'url = "([^"\r\n]+)"\n', input.decode()).group(1))
        self.host_calls.append((url.hostname, url.port))
        return SimpleNamespace(returncode=0, stdout=self.audio_read(url.port, url))

    def audio_read(self, port, url):
        source = {8080: "sab", 8081: "tidarr", 8981: "sab", 8982: "tidarr"}[port]
        self.assertEqual(url.path, "/api" if source == "sab" else "/api/sabnzbd/api")
        params = parse_qs(url.query, strict_parsing=True)
        self.assertEqual(set(params), {"mode", "apikey", "output", "start", "limit"})
        self.assertEqual(params["apikey"], [KEYS[source + "_key"]])
        self.assertEqual(params["output"], ["json"])
        self.assertEqual(params["start"], ["0"])
        self.assertEqual(len(params["mode"]), 1)
        return self.audio[source, params["mode"][0]]

    def app_read(self, host, port, path, key):
        self.read_calls.append((host, port))
        url = urlsplit(path)
        if port in (8981, 8982):
            self.assertEqual(host, "127.0.0.1")
            return self.audio_read(port, url)
        self.assertIn((host, port), (("lidarr-tidarr", 8080), ("127.0.0.1", 8980)))
        self.assertEqual(key, KEYS["tidarr_key"])
        self.assertEqual(url.path, "/api/lidarr")
        params = parse_qs(url.query, strict_parsing=True)
        kind = params["t"][0]
        if kind == "music":
            self.assertEqual(params["artist"], ["Müller & Test"])
            self.assertEqual(params["album"], ["PrivateTitle"])
        if kind == "search":
            self.assertEqual(params["q"], ["Müller & Test PrivateTitle"])
        return self.xml[port, kind]

    def snapshot(self, *, replay=None):
        self.doc = probe.capture(KEYS, 8, self.ref, replay=replay)
        self.now = self.doc["at"] + 1
        self.assertEqual(self.doc, json.loads(self.ref.read_bytes()))

    def check(self, state):
        report = probe.check(self.ops, self.profile, self.secrets)
        self.assertEqual(report["state"], state, report)
        self.assertEqual(all(c["passed"] for c in report["checks"]), state == "match")
        for raw in (*KEYS.values(), "PrivateHistoryName", "PrivateQueueName", "PrivateTitle",
                    "/private/album", "-test-id", "apikey="):
            self.assertNotIn(raw, json.dumps([self.doc, report]))
        return report

    def test_paired_search_and_both_clients_roundtrip_with_redacted_download_urls(self):
        self.assertCountEqual(self.host_calls, [("lidarr-audio", p) for p in (8080, 8081)] * 2)
        self.assertEqual(self.ref.stat().st_mode & 0o077, 0)
        self.check("match")
        self.assertCountEqual(self.read_calls, [("lidarr-tidarr", 8080), ("127.0.0.1", 8980)] * 3 +
                              [("127.0.0.1", 8981), ("127.0.0.1", 8982)] * 2)
        self.host_calls.clear()
        live = probe.capture(KEYS, 8, None, live=True)
        self.assertEqual(live["results"], self.doc["results"])
        self.assertCountEqual(self.host_calls, [("books-audio-quellen", p) for p in (8981, 8982)] * 2)

    def test_host_failure_preserves_previous_snapshot(self):
        saved = self.ref.read_bytes()
        for response in (SimpleNamespace(returncode=22, stdout=b""),
                         SimpleNamespace(returncode=0, stdout=b'{"error":"unavailable"}')):
            with patch("subprocess.run", return_value=response):
                with self.assertRaises((RuntimeError, ValueError, KeyError)):
                    probe.capture(KEYS, 9, self.ref)
            self.assertEqual(self.ref.read_bytes(), saved)

    def test_no_stale_future_wrong_revision_symlink_or_unreadable_reference_can_pass(self):
        self.ref.unlink()
        self.check("incomplete")
        backup = self.ref.with_suffix(".backup")
        backup.write_text(json.dumps(self.doc))
        self.ref.symlink_to(backup)
        self.check("incomplete")
        self.ref.unlink()
        for doc in (dict(self.doc, revision=7), dict(self.doc, at=self.now - 301),
                    dict(self.doc, at=self.now + 1), {}):
            with self.subTest(fields=list(doc)):
                self.ref.write_text(json.dumps(doc))
                self.check("incomplete")
        self.ref.write_bytes(b"not-json")
        self.check("incomplete")
        self.assertFalse(any(port in (8981, 8982) for _, port in self.read_calls))

    def test_partial_host_snapshot_and_missing_sab_key(self):
        partial = dict(self.doc["results"])
        del partial["tidarr-history"]
        self.ref.write_text(json.dumps(dict(self.doc, results=partial)))
        self.check("incomplete")
        self.ref.write_text(json.dumps(self.doc))
        del self.secrets["sab_key"]
        self.read_calls.clear()
        self.check("incomplete")
        self.assertNotIn(("127.0.0.1", 8981), self.read_calls)

    def test_bad_reference_shapes_cannot_produce_a_match_or_crash_the_checker(self):
        complete = self.doc["results"]
        history = complete["tidarr-history"]
        for invalid in (None, [], "unavailable", {"tidarr-history": None},
                        {**complete, "tidarr-history": dict(history, count="1")},
                        {**complete, "tidarr-history": dict(history, count=True)},
                        {**complete, "tidarr-history": dict(history, count=-1)},
                        {**complete, "tidarr-history": dict(history, digest="PrivateHistoryName")}):
            with self.subTest(kind=type(invalid).__name__):
                self.ref.write_text(json.dumps(dict(self.doc, results=invalid)))
                self.check("incomplete")

    def test_identical_empty_data_does_not_prove_a_working_pipeline(self):
        for k in self.xml:
            if k[1] != "caps":
                self.xml[k] = EMPTY
        self.check("incomplete")
        self.pairs.unlink()
        self.check("incomplete")

    def test_no_history_is_not_a_success_even_with_identical_queues(self):
        for source in ("sab", "tidarr"):
            self.audio[source, "history"] = slots("history")
        self.snapshot()
        self.check("incomplete")

    def test_each_search_type_needs_some_positive_evidence(self):
        for kind in ("music", "search"):
            with self.subTest(kind=kind), patch.dict(self.xml, {(p, kind): EMPTY for p in (8080, 8980)}):
                self.check("incomplete")

    def test_each_source_needs_history_or_independent_replay_evidence(self):
        for source in ("sab", "tidarr"):
            with self.subTest(source=source), patch.dict(self.audio, {(source, "history"): slots("history")}):
                self.snapshot()
                self.check("incomplete")

    def test_explicit_replay_only_covers_its_own_empty_source_and_is_visible(self):
        baseline = self.check("match")
        for source in ("sab", "tidarr"):
            with self.subTest(source=source), patch.dict(self.audio, {(source, "history"): slots("history")}):
                self.snapshot()
                proof = dict(digest="ae" * 32, cases=6)
                other = "tidarr" if source == "sab" else "sab"
                for evidence in ({other: dict(old=proof, new=proof)}, {source: dict(old=proof)},
                                 {source: dict(old=dict(proof, cases=5), new=proof)},
                                 {source: dict(old=proof, new=dict(proof, cases=5))},
                                 {source: dict(old=dict(proof, digest="short"), new=dict(proof, digest="short"))},
                                 {source: dict(old=proof, new=dict(proof, digest="be" * 32))}):
                    self.ref.write_text(json.dumps(dict(self.doc, replay=evidence)))
                    result = probe.check(self.ops, self.profile, self.secrets)
                    self.assertNotEqual(result["state"], "match")
                    self.assertTrue(any(not c["passed"] for c in result["checks"]))
                replay = {source: dict(old=proof, new=proof)}
                self.snapshot(replay=replay)
                report = self.check("match")
                self.assertGreater(len(report["checks"]), len(baseline["checks"]))

    def test_replay_does_not_override_real_history_discrepancies(self):
        proof = dict(digest="de" * 32, cases=8)
        replay = {"tidarr": dict(old=proof, new=proof)}
        self.ref.write_text(json.dumps(dict(self.doc, replay=replay)))
        self.audio["tidarr", "history"] = slots("history")
        self.check("different")

    def test_differences_in_search_content_and_capabilities_with_matching_counts(self):
        for kind, field in (("music", "title"), ("music", "category"), ("search", "guid"),
                            ("search", "enclosure"), ("search", "attr"), ("caps", "music-search")):
            with self.subTest(kind=kind, field=field):
                doc = ET.fromstring(self.xml[8980, kind])
                if field == "enclosure":
                    doc.find(".//enclosure").set("length", "123")
                elif field == "attr":
                    doc.find(".//{*}attr").set("value", "other")
                elif kind == "caps":
                    doc.find(".//music-search").set("available", "no")
                elif field == "guid":
                    doc.find(".//guid").text = "46-lossless"
                else:
                    doc.find("channel/item/" + field).text = "Other"
                with patch.dict(self.xml, {(8980, kind): ET.tostring(doc)}):
                    self.check("different")

    def test_history_status_id_release_path_category_and_order_are_significant(self):
        row = private("sab", "history")
        other = dict(row, nzo_id="second")
        self.audio["sab", "history"] = slots("history", row, other)
        self.snapshot()
        self.audio["sab", "history"] = slots("history", other, row)
        self.check("different")
        for key, value in (("nzo_id", "new"), ("status", "Verifying"), ("name", "Other"),
                           ("storage", "/other/album"), ("category", "movie"), ("fail_message", "blocked")):
            with self.subTest(field=key):
                self.audio["sab", "history"] = slots("history", dict(row, **{key: value}), other)
                self.check("different")

    def test_transfer_counters_are_volatile_but_queue_state_is_significant(self):
        row = private("tidarr", "queue")
        self.audio["tidarr", "queue"] = slots("queue", dict(row, timeleft="0:00:05", speed=9))
        self.check("match")
        self.audio["tidarr", "queue"] = slots("queue", dict(row, status="Verifying"))
        self.check("different")
        self.audio["tidarr", "queue"] = slots("queue", dict(row, filename="ChangedName"))
        self.check("different")

    def test_matching_malformed_documents_are_not_valid_reference_results(self):
        for kind, body in (("caps", b"<caps><searching><error/></searching></caps>"),
                           ("music", b"<rss><channel><item><title>X</title><guid>46-lossless</guid>"
                                     b"<enclosure/></item></channel></rss>")):
            with self.subTest(kind=kind), patch.dict(self.xml, {(p, kind): body for p in (8080, 8980)}):
                self.check("error")
        for change in (dict(status=23), dict(nzo_id=True)):
            body = slots("history", dict(private("sab", "history"), **change))
            with self.subTest(field=next(iter(change))), patch.dict(self.audio, {("sab", "history"): body}):
                self.check("error")
                with self.assertRaises((ValueError, RuntimeError)):
                    probe.capture(KEYS, 8, self.ref)

    def test_invalid_xml_or_json_throws_no_unredacted_response_and_never_matches(self):
        for invalid in (b"<rss>", b"<error/>", b"<rss><channel><item/></channel></rss>",
                        b"<rss><channel><error/></channel></rss>"):
            with patch.dict(self.xml, {(8980, "search"): invalid}):
                self.check("error")
        with patch.dict(self.xml, {(8080, "caps"): b"<caps><searching/></caps>"}):
            self.check("error")
        for bad in (b"", b"{}", b'{"queue":{"slots":{}}}', slots("queue", {}), slots("queue", None),
                    slots("queue", {"nzo_id": "missing-status"}), slots("queue", {"status": "Completed"})):
            with patch.dict(self.audio, {("tidarr", "queue"): bad}):
                self.check("error")
        with patch.object(probe, "read", side_effect=OSError(KEYS["tidarr_key"])):
            self.check("error")

    def test_reject_invalid_probe_sets_before_search(self):
        for raw in ([], [["A", "B"]] * 7, [["A", " "]], [["A" * 151, "B"]], {"artist": "X"}):
            self.pairs.write_text(json.dumps(raw))
            if raw == []:
                self.assertEqual(probe.probes(self.pairs.parent), [])
            else:
                with self.assertRaises(ValueError):
                    probe.probes(self.pairs.parent)
        self.pairs.write_bytes(b" " * 8193)
        with self.assertRaises(ValueError):
            probe.probes(self.pairs.parent)
        self.pairs.unlink()
        self.pairs.symlink_to(self.ref)
        with self.assertRaises(ValueError):
            probe.probes(self.pairs.parent)


class Transport(unittest.TestCase):
    def test_premature_eof_is_rejected_even_if_bytes_form_valid_json(self):
        # http.client.read(limit) can return a prefix on EOF without raising IncompleteRead.
        with patch.object(probe.http.client, "HTTPConnection") as factory:
            conn = factory.return_value
            for length in (b"Content-Length: 2\r\n", b"", b"Content-Length: 42\r\n"):
                message = b"HTTP/1.1 200 OK\r\n" + length + b"\r\n{}"
                with http.client.HTTPResponse(SimpleNamespace(makefile=lambda *_: io.BytesIO(message))) as response:
                    response.begin()
                    conn.getresponse.return_value = response
                    if b"42" in length:
                        with self.assertRaises(ValueError):
                            probe.read("local-fixture", 8080, "/api", None)
                    else:
                        self.assertEqual(probe.read("local-fixture", 8080, "/api", None), b"{}")

    def test_http_status_length_and_connection_cleanup(self):
        with patch.object(probe.http.client, "HTTPConnection") as factory, patch.object(probe, "MAX", 4):
            conn = factory.return_value
            response = conn.getresponse.return_value
            response.length = 0
            for status, body in ((200, b"body"), (200, b"large"), (302, b""), (500, b"")):
                response.status = status
                response.read.return_value = body
                conn.reset_mock()
                if status == 200 and len(body) == 4:
                    self.assertEqual(probe.read("local-fixture", 8080, "/api", "fixture"), body)
                else:
                    with self.assertRaises(ValueError):
                        probe.read("local-fixture", 8080, "/api", "fixture")
                conn.request.assert_called_once_with("GET", "/api", headers={"X-Api-Key": "fixture"})
                response.read.assert_called_once_with(5)
                conn.close.assert_called_once()

    def test_no_mutating_requests_can_be_built(self):
        for args in (("other", "history"), ("sab", "delete"), ("tidarr", "addfile"), ("sab", "history&name=delete")):
            with self.assertRaises(ValueError):
                probe.query(*args, "fixture")


if __name__ == "__main__":
    unittest.main()
