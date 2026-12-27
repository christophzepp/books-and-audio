"""Powarr-style deletion rationale while an isolated worker runs."""

import json
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet

import ai22_providers
import rationale25
import runtime22
from operations22 import Operations


class Stream(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ops = Operations(tmp.name, Fernet.generate_key())

    def test_plain_content_before_final_and_parallel_job(self):
        for proto in ("ollama", "compatible"):

            def event(delta, last=False):
                if proto == "ollama":
                    content = dict(message=dict(content=delta, thinking="hidden"), done=last)
                    return (json.dumps(content, ensure_ascii=False) + "\n").encode()
                content = dict(choices=[dict(delta=dict(content=delta, reasoning="hidden"))])
                return (
                    "data: "
                    + json.dumps(content, ensure_ascii=False)
                    + "\r\n\r\n"
                    + ("data: [DONE]\n\n" if last else "")
                ).encode()

            job = self.ops.submit("music22", rationale25.ACTIONS[0], {})
            other = self.ops.submit("ai22", "state", {})
            first = event('{"confidence":0.95,"candidate_id":null,"reason":"Grüße aus der Bibliothek ')
            last = event('am Morgen."}', True)
            cut = first.index("ü".encode()) + 1
            chunks = iter([first[:cut], first[cut:], last, b""])
            seen = []

            def read(n):
                seen.append(self.ops.poll(job))
                return next(chunks)

            def handle(*args):
                result = ai22_providers._request(
                    dict(url="http://127.0.0.1:8081", local=True, protocol=proto),
                    "api-key-value",
                    "/api",
                    {},
                    time.monotonic() + 3,
                    stream=True,
                )
                row = result if proto == "ollama" else result["choices"][0]
                text = json.loads(row["message"]["content"])["reason"]
                return {"reason": text}

            with patch("http.client.HTTPConnection") as conn:
                res = conn.return_value.getresponse.return_value.__enter__.return_value
                res.status = 200
                res.read1.side_effect = read
                conn.return_value.sock = None
                runtime22.execute(
                    self.ops, "music22", SimpleNamespace(handle=handle), {"root": self.ops.root}
                )
            self.assertNotIn("draft", seen[1])
            self.assertEqual(seen[2]["draft"], "Grüße aus der Bibliothek")
            self.assertIsNone(seen[2]["result"])
            self.assertNotIn("draft", self.ops.poll(other))
            final = self.ops.poll(job)
            self.assertEqual(final["result"], {"reason": "Grüße aus der Bibliothek am Morgen."})
            self.assertNotIn("draft", final)
            self.assertIsNone(rationale25.sink.get())

    def test_partial_json_and_redaction(self):
        preview = rationale25.visible
        self.assertEqual(preview('{"x":{"reason":"Falscher Text ', ""), "")
        self.assertEqual(preview('{"reasoning":"Falscher Text ', ""), "")
        self.assertEqual(preview('{"reason":"Erste Regel 123 456 getestet ', "123 456"), "")
        self.assertEqual(preview('{"reason":"Erste Regel 123 45', "123 456"), "Erste Regel")
        self.assertNotIn("geheim", preview('{"reason":"Ordner /geheim/privat prüfen ', ""))

    def test_aborted_response_is_not_a_result(self):
        job = self.ops.submit("music22", rationale25.ACTIONS[1], {})
        self.ops.claim("music22")
        with rationale25.observe(self.ops, job):
            rationale25.sink.get()("Prüfung")
        self.ops.clock = lambda: time.time() + 125
        self.assertIsNone(self.ops.claim("music22"))
        self.assertEqual(self.ops.poll(job), dict(id=job, state="unknown", result=None))
