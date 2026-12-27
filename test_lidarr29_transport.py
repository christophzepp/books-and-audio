"""Use real HTTPResponse framing on in-memory streams, without Docker or sockets."""
import contextlib
import http.client
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from lidarr29_engine import gate167, indexer, sab_history


@contextlib.contextmanager
def upstream(payload, framing):
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
    if framing in ("length", "short"):
        # All these payloads are valid JSON, even when the response ends prematurely.
        length = len(payload) + (5 if framing == "short" else 0)
        wire = head + b"Content-Length: %d\r\n\r\n" % length + payload
    elif framing == "close":
        wire = head + b"Connection: close\r\n\r\n" + payload
    else:
        wire = head + b"Transfer-Encoding: chunked\r\n\r\n%x\r\n" % len(payload) + payload + b"\r\n"
        if framing == "chunked":
            wire += b"0\r\n\r\n"
    sock = SimpleNamespace(makefile=lambda *_: io.BytesIO(wire))
    with http.client.HTTPResponse(sock) as response, patch.object(http.client, "HTTPConnection") as factory:
        response.begin()
        conn = factory.return_value
        conn.getresponse.return_value = response
        yield conn
        conn.close.assert_called_once()


class UpstreamFraming(unittest.TestCase):
    queue = b'{"queue":[],"total":0,"offset":0}'
    history = b'{"history":{"slots":[]}}'

    def setUp(self):
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Network forbidden")))
        self.backend = indexer.Backend("http://fixture:8484", "fixture-only")
        self.guard = SimpleNamespace(native=self.backend, shadow=False)

    def query_gate(self, source, framing):
        gate = Mock()
        gate.filter.side_effect = lambda _, history: history
        handler = SimpleNamespace(
            client_address=("127.0.0.1", 1), headers=http.client.HTTPMessage(), command="GET",
            path=gate167.PATHS[source] + "?mode=history&output=json", respond=Mock(),
            server=SimpleNamespace(gate=gate, source=source, shadow=True, server_port=8981,
                                   backend=self.backend.parts))
        with upstream(self.history, framing), contextlib.redirect_stdout(io.StringIO()):
            gate167.Handler.handle_api(handler)
        handler.respond.assert_called_once()
        status, body = handler.respond.call_args.args[:2]
        return status, json.loads(body), gate

    def test_complete_replies_with_and_without_content_length(self):
        for framing in ("length", "close", "chunked"):
            with self.subTest(framing=framing):
                with upstream(self.queue, framing):
                    self.assertEqual(sab_history._queue_rows({}, self.guard), [])
                with upstream(b"[]", framing):
                    self.assertEqual(self.backend.get("/api/v1/artist"), b"[]")
                for source in (8080, 8081):
                    status, data, gate = self.query_gate(source, framing)
                    self.assertEqual((status, data), (200, json.loads(self.history)))
                    gate.filter.assert_called_once_with(source, {"slots": []})

    def test_incomplete_native_queue_prevents_reservation_and_submission(self):
        descriptor = b'<meta type="title">Tidarr Album 42|lossless</meta>'
        for framing in ("short", "missing-chunk"):
            with self.subTest(framing=framing), upstream(self.queue, framing) as conn, \
                    patch.object(sab_history, "_reserve") as reserve:
                status, _, _ = sab_history.forward_sab("POST", "mode=addfile", {}, descriptor, guard=self.guard)
                self.assertEqual(status, 503)
                reserve.assert_not_called()
                conn.request.assert_called_once()
                self.assertEqual(conn.request.call_args.args[:2], ("GET", sab_history.QUEUE_PATH))

    def test_incomplete_gate_response_never_reaches_the_audio_filter(self):
        for source in (8080, 8081):
            for framing in ("short", "missing-chunk"):
                with self.subTest(source=source, framing=framing):
                    status, data, gate = self.query_gate(source, framing)
                    self.assertEqual(status, 503)
                    self.assertIs(data["status"], False)
                    gate.filter.assert_not_called()

    def test_incomplete_catalogue_is_rejected_before_it_can_be_cached(self):
        payload = b'{"albums":{"items":[]}}'
        for framing in ("short", "missing-chunk"):
            with self.subTest(framing=framing), upstream(payload, framing):
                search = indexer.Search(self.backend, self.guard, "DE")
                with self.assertRaises(indexer.Problem) as failure:
                    search.catalog("Test")
                self.assertEqual(failure.exception.status, 503)
                self.assertEqual(len(search.cache), 0)
                self.assertFalse(search.inflight)


if __name__ == "__main__":
    unittest.main()
