import unittest
from unittest.mock import patch

import discovery25_cache as cache
import discovery25_proxy as proxy
import music22
import music_discovery
import test_music_transfer22 as original


class Proxy(unittest.TestCase):
    def setUp(self):
        self.case = original.Transfers()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.invoke = self.case.invoke

    def test_artist_cache_auto_and_custom(self):
        self.invoke("save", source="deezer")
        self.invoke(
            "proxy_save",
            source="custom",
            custom="https://owner/meta",
            quantity=3,
            timeout=18,
            auto=True,
            consent=True,
            cache_dir="Artist",
        )
        with (
            patch.object(proxy, "request", return_value=[{"name": "Alpha", "gid": "key"}]) as lookup,
            patch.object(music_discovery, "request", return_value={"data": [{"id": "123", "name": "Alpha"}]}),
        ):
            out = self.invoke("fetch", source="deezer", query="Alpha", mode="artist")
            self.assertEqual(out["artists"]["rows"][0]["ref"], "key")
            self.assertTrue(self.invoke("proxy_artist", query="Alpha", consent=True)["cached"])
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(
                lookup.call_args.args[:2], ("https://owner/meta/search", {"type": "artist", "query": "alpha"})
            )
            self.assertEqual(lookup.call_args.kwargs["read_timeout"], 18)
        with self.assertRaises(ValueError):
            self.invoke("proxy_artist", query="Alpha")
        with self.assertRaises(ValueError):
            self.invoke("proxy_save", source="custom", custom="https://name:secret@owner")

    def test_deezer_related_must_be_unique(self):
        self.invoke("save", source="deezer")
        self.invoke("proxy_save", source="related", cache_hours=0)
        data = [{"name": "Alpha", "id": 7}, {"name": "Alpha", "id": 8}]
        with patch.object(proxy, "request", return_value={"data": data}), self.assertRaises(ValueError):
            self.invoke("proxy_artist", query="Alpha", consent=True)
        with patch.object(
            proxy, "request", side_effect=[{"data": data[:1]}, {"data": [{"name": "Beta", "id": 9}]}]
        ):
            self.assertEqual(
                self.invoke("proxy_artist", query="Alpha", consent=True)["rows"][0]["artist"], "Beta"
            )

    def test_nvme_cache_safe_path_and_paging(self):
        with self.assertRaises(ValueError):
            self.invoke("save", source="lastfm", key="test", cache_dir="..")
        self.invoke(
            "save", source="lastfm", key="test", cache_dir="Music", storage="nvme", first_page=2, page_size=1
        )
        with patch.object(
            music_discovery,
            "request",
            return_value={"similarartists": {"artist": [{"name": "First"}, {"name": "Next"}]}},
        ) as req:
            for _ in range(2):
                out = self.invoke("fetch", source="lastfm", query="Alpha")
                self.assertEqual(out["rows"][0]["artist"], "Next")
            self.assertEqual(req.call_count, 1)
            self.assertEqual(req.call_args.args[1]["limit"], 2)
        self.assertNotIn("test", str(cache.content(self.case.ctx, "Music", "lastfm")))
        root = self.case.root
        (root / "discovery-cache" / "link").symlink_to(root)
        with self.assertRaises(ValueError):
            cache.content(self.case.ctx, "link", "probe", {})

    def test_original_adaptive_weights(self):
        with self.assertRaises(ValueError):
            self.invoke("proxy_save", weights={"LearningRateDecay": -1})
        self.invoke("proxy_save", adaptive=True, weights={"MinCallsForReliableMetrics": 1})
        with music22.database(self.case.ctx) as db:
            self.assertFalse(proxy.allow(db, "artist", 0, 6))
            for _ in range(8):
                proxy.update(db, "artist", 1, 0)
            self.assertTrue(proxy.allow(db, "artist", 0, 6))
            self.assertFalse(proxy.allow(db, "artist", 0, 20))

    def test_gallery_only_allowed_id_and_scoped_cache(self):
        import discovery25_portraits as photos
        import discovery25_samples as clips

        self.invoke("save", source="lastfm", key="test-secret")
        query = {"artist": "Alpha & Beta"}
        with self.assertRaises(ValueError):
            self.invoke("lastfm_portrait", **query)
        link = '<a href="/+images/' + "a" * 32 + '">'
        body = link.replace("a", "b") + '<ul class="image-list">' + link + link + "</ul>"
        self.assertEqual(photos.extract(body), [photos.ORIGIN + "a" * 32 + ".jpg"])
        self.assertFalse(photos.extract(link))
        self.assertFalse(
            clips.locator("https://lastfm.freetls.fastly.net.invalid/i/u/" + "a" * 32 + ".jpg", "picture")
        )
        self.assertTrue(clips.locator(photos.ORIGIN + "a" * 32 + ".jpg", "picture"))
        with patch.object(photos.requests, "Session") as s:
            get = s.return_value.__enter__.return_value.get
            reply = get.return_value.__enter__.return_value
            reply.status_code = 200
            reply.headers = {"Content-Type": "text/html; charset=utf-8"}
            reply.iter_content.return_value = [body.encode()]
            result = self.invoke("lastfm_portrait", **query, consent=True)
            self.assertTrue(result["samples"][0]["picture"].startswith("/api/care-audio/radio/picture/"))
            self.assertNotIn("test-secret", str(get.call_args))
            self.assertEqual(get.call_args.args[0], "https://www.last.fm/music/Alpha+%26+Beta/+images")
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(result, self.invoke("lastfm_portrait", **query, consent=True))
            self.assertEqual(get.call_count, 1)
