"""Exercise the application release check without contacting the vendor."""
from io import BytesIO
import unittest
from unittest.mock import patch

import hibiscus38 as mod
from releases35 import ReleaseError


HOST = "www.willuhn.de"
BASE = "/products/hibiscus-server/"
TAG = "2.12.4"
LATEST = "2.14.0"
SHA = "6b1946bd9b838d8abca934fb82cf406d9dd12fc30bd04719c211f51d982b516e"


def page(version=LATEST):
    item = f"hibiscus-server-{version}.zip"
    return (f'<tr><td>Hibiscus Server {version}</td><td><a href="releases/{item}">{item}</a></td>'
            f'<td><a title="{item}.asc" href="releases/{item}.asc">PGP</a>&nbsp;'
            f'<a title="{item}.SHA-256" href="releases/{item}.SHA-256">SHA-256</a></td></tr>'
            '<tr><td><a href="releases/nightly/hibiscus-server-2.15.0-nightly.zip">Nightly</a></td></tr>').encode()


def checksum(version=LATEST):
    return f"{SHA} *hibiscus-server-{version}.zip\r\n".encode()


class Reply:
    def __init__(self, value, status=200, **headers):
        self.read1 = BytesIO(value).read1
        self.status = status
        self.headers = headers

    def getheaders(self):
        return list(self.headers.items())

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


class Hibiscus(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(mod.http.client, "HTTPSConnection")
        self.connect = patcher.start()
        self.addCleanup(patcher.stop)
        self.conn = self.connect.return_value

    def poll(self, *answers, previous=None, tag=TAG):
        self.conn.getresponse.side_effect = answers
        return mod.stable(tag, previous)

    def test_vendor_format_fixed_urls_and_never_request_zip(self):
        state, events, details = self.poll(
            Reply(page(), **{"Content-Type": "text/html; charset=UTF-8"}),
            Reply(checksum(), **{"Content-Type": "application/zip", "Content-Length": "94"}))
        self.assertEqual((state["highest"], events, details["latest"]), (LATEST, [], LATEST))
        self.assertTrue(details["newer"] and details["initial"])
        self.assertEqual(details["archive_sha256"], SHA)
        self.assertNotIn("Docker", details["summary"])
        self.assertEqual(self.conn.close.call_count, 2)
        self.assertEqual([call.args for call in self.conn.request.call_args_list],
                         [("GET", BASE + "download.php"),
                          ("GET", BASE + "releases/hibiscus-server-2.14.0.zip.SHA-256")])
        for connection, request in zip(self.connect.call_args_list, self.conn.request.call_args_list):
            self.assertEqual(connection.args, (HOST,))
            self.assertTrue(0 < connection.kwargs["timeout"] <= 7)
            self.assertEqual(set(request.kwargs["headers"]), {"User-Agent", "Accept-Encoding", "Connection"})

    def test_only_new_application_version_emits_event(self):
        old, _, first = self.poll(Reply(page(TAG)), Reply(checksum(TAG)))
        self.assertFalse(first["newer"])
        current, events, details = self.poll(Reply(page()), Reply(checksum()), previous=old)
        self.assertEqual(details["changed"], 1)
        self.assertEqual(len(events), 1)
        self.assertIn("Anwendungsversion", events[0]["title"])
        self.assertIn(LATEST, events[0]["message"])
        self.assertIn("https://" + HOST + BASE + "download.php", events[0]["message"])
        self.assertNotIn("Container", str(events))
        self.assertFalse(self.poll(Reply(page()), Reply(checksum()), previous=current)[1])
        self.assertTrue(self.poll(Reply(page()), Reply(checksum()), previous={"source": "other"})[2]["initial"])
        with self.assertRaises(ReleaseError):
            self.poll(Reply(page(TAG)), previous=current)

    def test_malformed_input_does_not_make_requests(self):
        for tag in ("../../", "1.2.3-beta", "latest", "v2.12.4", "2.1.1?x=y", None, 2, "2.12.04"):
            with self.subTest(tag=tag), self.assertRaises(ReleaseError):
                mod.stable(tag, {})
        with self.assertRaises(ReleaseError):
            mod.stable(TAG, [])
        self.connect.assert_not_called()

    def test_missing_ambiguous_or_untrusted_link(self):
        for html in (b"", b"\xff", b"<script>" + page() + b"</script>", page() + page(TAG),
                     page().replace(b"releases/", b"https://untrusted.invalid/"),
                     page().replace(b"2.14.0", b"2.14.0-beta.1"),
                     page().replace(b'0.zip"', b'0.zip?ref=1"'),
                     page().replace(b".SHA-256", b".sha1"),
                     page().replace(b"0.zip.SHA-256", b"1.zip.SHA-256"),
                     page().replace(b"<td><a title=", b"</tr><tr><td><a title=")):
            with self.subTest(html=html[:40]), self.assertRaises(ReleaseError):
                self.poll(Reply(html))

    def test_reject_bad_checksum_or_different_archive(self):
        for data in (b"", b"bad", checksum(TAG), checksum() * 2, checksum().replace(b" *", b" *../"),
                     checksum()[1:], checksum() + b"\x00", b"a" * 513):
            with self.subTest(data=data[:30]), self.assertRaises(ReleaseError):
                self.poll(Reply(page()), Reply(data))

    def test_redirect_limit_and_transport_errors(self):
        for reply in (Reply(page(), 302, Location="https://untrusted.invalid/"), Reply(page(), 404),
                      Reply(page(), **{"Content-Length": "1"}), Reply(page(), **{"Content-Encoding": "gzip"}),
                      Reply(b"x" * (128 * 1024) + page()), TimeoutError(), mod.http.client.IncompleteRead(b"")):
            with self.subTest(reply=reply), self.assertRaises(ReleaseError):
                self.poll(reply)
        with self.assertRaises(ReleaseError) as raised:
            self.poll(Reply(page()), Reply(b"", 429, **{"Retry-After": "123"}))
        self.assertEqual(raised.exception.retry_after, 123)
        self.assertEqual(self.conn.close.call_count, self.connect.call_count)
        with patch.object(mod.time, "monotonic", side_effect=[0, 1, 25]), self.assertRaises(ReleaseError):
            self.poll(Reply(page()))
        self.connect.side_effect = OSError("TLS setup failed")
        with self.assertRaises(ReleaseError):
            self.poll()
