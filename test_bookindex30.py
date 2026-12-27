"""Read-only fixtures for the original catalog and TidarrEpisodeIdentityTests.patch cases."""
import concurrent.futures
import contextlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

import bookcatalog30 as catalog
import bookindex30 as idx


def item(ident=116, artist="Benjamin Blümchen", title="Folge 48: kriegt ein Geschenk", **fields):
    return dict(dict(id=ident, artist=dict(name=artist), title=title, numberOfTracks=7,
                     releaseDate="2020-07-14", audioQuality="LOSSLESS", allowStreaming=True), **fields)


def reference(**fields):
    return dict(dict(id=48, series="Benjamin Blümchen", seriesNumber="48", authors=["Elfie Donnelly"],
                     title="Benjamin kriegt ein Geschenk", basePath="/audio-dramas", language="german"), **fields)


def audiobook(ident=35, title="Das Geheimnis (Hörbuch)", **fields):
    return item(ident, "Johanna Kapitel", title, **fields)


TERM = "Benjamin Blümchen Folge 48 kriegt ein Geschenk"
DEFAULT = "Benjamin kriegt ein Geschenk Elfie Donnelly"
NS = {"n": "http://www.newznab.com/DTD/2010/feeds/attributes/"}


class Upstream:
    def __init__(self):
        self.items = [item()]
        self.calls = []

    def album(self, ident):
        self.calls.append(ident)
        return json.dumps(self.items[0]).encode() if self.items else None

    def search(self, query):
        self.calls.append(query)
        return json.dumps(dict(albums=dict(items=self.items))).encode()


class BookIndexTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.links = [], []
        self.rows = [item()]
        self.config = dict(origin="http://indexer.invalid", language="de", library=[reference()])

    def link(self, rel, quality):
        self.links.append((rel.album_id, quality))
        return f"http://indexer.invalid/grab/opaque-{len(self.links)}.nzb"

    def fetch(self, query):
        self.calls.append(query)
        return self.rows

    def feed(self, q=DEFAULT, **params):
        return ET.fromstring(idx.respond(dict(q=q, **params), self.config, self.fetch, self.link))

    def test_scoped_caps_and_health(self):
        caps = self.feed(t="caps")
        self.assertIn("author", caps.find("searching/book-search").get("supportedParams"))
        self.assertEqual("3030", caps.find("categories/category/subcat").get("id"))
        for kwargs in (dict(q=""), dict(cat="7020,7030"), dict(cat="3040,"), dict(offset="1000"),
                       dict(limit="0"), dict(q="https://attacker.invalid/album/116")):
            self.assertFalse(self.feed(**kwargs).findall("channel/item"))
        self.assertEqual((self.calls, self.links), ([], []))

    def test_real_listenarr_query(self):
        root = self.feed(t="search", cat="3000,3030", limit="100", extended="1", apikey="do-not-forward")
        self.assertEqual(self.calls, [TERM])
        self.assertEqual(self.links, [("116", "lossless")])
        self.assertNotIn("do-not-forward", ET.tostring(root, encoding="unicode"))
        row = root.find("channel/item")
        self.assertEqual("TIDAL-AUDIOBOOK-116", row.findtext("guid"))
        self.assertEqual("Elfie Donnelly - Benjamin Blümchen, Bk 48 - Benjamin kriegt ein Geschenk [FLAC]",
                         row.findtext("title"))
        self.assertEqual(self.config["origin"] + "/grab/opaque-1.nzb", row.findtext("link"))
        self.assertEqual(row.findtext("link"), row.find("enclosure").get("url"))
        fields = {a.get("name"): a.get("value") for a in row.findall("n:attr", NS)}
        self.assertEqual("3030", fields["category"])
        self.assertEqual("Elfie Donnelly", fields["author"])
        self.assertEqual("7", fields["files"])
        self.assertEqual("Benjamin Blümchen", fields["artist"])
        self.assertEqual("Folge 48: kriegt ein Geschenk", fields["album"])

    def test_automatic_query_requires_exact_number_and_title(self):
        for artist, album, expected in (
                ("Benjamin Blümchen", "048/kriegt ein Geschenk", True),
                ("Benjamin Blümchen", "Folge 48: kriegt ein Geschenk", True),
                ("Benjamin Blümchen", "Folge 47: kriegt ein Geschenk", False),
                ("Benjamin Blümchen", "Folge 48: kriegt kein Geschenk", False),
                ("Benjamin Blümchen", "Folge 48: kriegt ein Geschenk - Remix", False),
                ("Benjamin Blümchen", "Folge 48: kriegt ein Geschenk (Live)", False),
                ("Benjamin Bär", "Folge 48: kriegt ein Geschenk", False)):
            self.rows = [item(artist=artist, title=album)]
            with self.subTest(artist=artist, album=album):
                self.assertEqual(expected, bool(self.feed().findall("channel/item")))
        for fields in (dict(language="English"), dict(version="Remix"), dict(version="Live"),
                       dict(allowStreaming=False), dict(audioModes=["DOLBY_ATMOS"]), dict(numberOfTracks=False),
                       dict(title="Folge 48: kriegt ein Geschenk\x00")):
            self.rows = [item(**fields)]
            with self.subTest(fields=fields):
                self.assertFalse(self.feed().findall("channel/item"))

    def test_reference_checks(self):
        for fields in (dict(subtitle="Fassung 2"), dict(seriesNumber="1.5"), dict(seasonNumber="1"),
                       dict(seriesMemberships=[dict(seriesName="Benjamin Blümchen", seriesNumber="47")])):
            self.config["library"] = [reference(**fields)]
            with self.subTest(fields=fields):
                self.assertFalse(self.feed().findall("channel/item"))
        self.config["library"] = [reference(subtitle="Benjamin Blümchen, Folge 48")]
        self.assertEqual(1, len(self.feed().findall("channel/item")))
        self.config["library"].append(reference(id=49, seriesNumber="49"))
        self.assertFalse(self.feed().findall("channel/item"))
        self.config["library"] = [reference(narrators=["Max Muster"])]
        self.rows = [item(narrator="Andere Stimme")]
        self.assertFalse(self.feed().findall("channel/item"))
        self.rows = [item(narrator="Max Muster")]
        self.assertTrue(self.feed().findall("channel/item"))

    def test_full_series_fork_queries(self):
        ref = reference(title="Benjamin Blümchen als Rettungselefant", seriesNumber="148",
                        basePath="/download", genres=["Hörspiel"])
        self.config["library"] = [ref]
        self.rows = [item(title="Folge 148: als Rettungselefant")]
        for query in (ref["title"], ref["title"] + " Elfie Donnelly"):
            self.assertEqual(1, len(self.feed(query).findall("channel/item")))
            self.assertEqual("Benjamin Blümchen Folge 148 als Rettungselefant", self.calls[-1])
        self.assertEqual("Benjamin Blümchen als Rettungselefant",
                         idx.series_query(dict(ref, basePath="/audiobooks", genres=[])))

    def test_chaptarr_filters_and_paging(self):
        self.rows = [audiobook(i + 1, title=f"Das Geheimnis Band {i + 1} (Hörbuch)", narrator="Narrator")
                     for i in range(3)]
        params = dict(q="", t="book", cat="3030", author="Johanna Kapitel", title="Das Geheimnis",
                      offset="1", limit="1", year="2020")
        root = self.feed(**params)
        self.assertEqual(["Johanna Kapitel Das Geheimnis"], self.calls)
        self.assertEqual([("2", "lossless")], self.links)
        self.assertEqual(dict(offset="1", total="3"), root.find("channel/n:response", NS).attrib)
        self.assertEqual("TIDAL-AUDIOBOOK-2", root.findtext("channel/item/guid"))
        for changed in (dict(year="2021"), dict(narrator="N.N."), dict(author="Anderer Autor")):
            self.assertFalse(self.feed(**dict(params, **changed)).findall("channel/item"))
        self.assertEqual(1, len(self.feed(**params, narrator="Narrator").findall("channel/item")))

    def test_profile_and_ambiguity_preview_matches_feed(self):
        self.rows = [item(1), item(1), item(2)]
        hits = idx.preview(dict(q=DEFAULT), self.config, self.fetch)
        self.assertEqual(2, len(hits))
        self.assertTrue(all(not row["accepted"] and row["reason"] for row in hits))
        self.assertFalse(self.feed().findall("channel/item"))
        self.assertFalse(self.links)
        self.rows = [item()]
        self.config.update(dramas=False)
        self.assertFalse(self.feed().findall("channel/item"))
        self.rows = [audiobook(10, title="Das Geheimnis Hörbuch (gekürzt)"),
                     audiobook(11, title="Das Geheimnis Hörbuch (ungekürzt)")]
        self.assertEqual("TIDAL-AUDIOBOOK-11", self.feed("Das Geheimnis").findtext("channel/item/guid"))
        self.config["unabridged"] = False
        candidates = idx.preview(dict(q="Das Geheimnis"), self.config, self.fetch)
        self.assertEqual(["Mehrdeutige Ausgabe"] * 2, [hit["reason"] for hit in candidates])
        self.config["unabridged"] = True
        self.config["audiobooks"] = False
        self.assertFalse(self.feed("Das Geheimnis").findall("channel/item"))

    def test_strict_approved_series_and_unconfirmed_title(self):
        self.config.update(approved_series=["BENJAMIN BLÜMCHEN"])
        self.assertTrue(self.feed().findall("channel/item"))
        self.config.update(approved_series=["Andere Serie"])
        self.assertFalse(self.feed().findall("channel/item"))
        self.config.update(library=[], approved_series=[])
        self.assertFalse(self.feed("Benjamin Blümchen Folge 48 kriegt kein Geschenk").findall("channel/item"))
        self.assertEqual("Benjamin Blümchen - Folge 48: kriegt ein Geschenk [FLAC]",
                         self.feed(TERM).findtext("channel/item/title"))

    def test_unsafe_music_and_non_lossless_filtered(self):
        for entry in (item(title="Songs (Original-Hörspiel)"), item(title="Soundtrack Folge 48: Geschenk"),
                      item(title="Vol. 1"), item(audioQuality="HIGH"), item(id="12/../../../x"),
                      item(artist="Die drei !!!", title="Folge 48: kriegt ein Geschenk")):
            self.rows = [entry]
            self.assertFalse(self.feed().findall("channel/item"))
        self.assertFalse(self.links)

    def test_protocol_errors_fail_closed(self):
        for kwargs in (dict(t="music"), dict(q="x" * 513), dict(limit="-1"), dict(offset="1.2"),
                       dict(q="\x00"), dict(episode="0"), dict(season="1e3"), dict(year="extra")):
            with self.assertRaises(ValueError):
                self.feed(**kwargs)
        self.assertEqual([], self.calls)


class BookCatalogTest(unittest.TestCase):
    def setUp(self):
        self.native = Upstream()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "jobs.sqlite3"

    def test_cached_matches_reuse_legacy_schema(self):
        now = int(time.time())
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE verified_catalog (album_id TEXT PRIMARY KEY, artist, album, tracks, size, date, verified)")
            db.execute("INSERT INTO verified_catalog VALUES('116','Benjamin Blümchen','Folge 48: kriegt ein Geschenk',"
                       "7,9000,'',?)", (now,))
        adapter = idx.Catalog(self.native, self.path)
        self.assertEqual("116", adapter.lookup(TERM)[0].album_id)
        self.assertEqual("116", adapter.lookup(DEFAULT)[0].album_id)
        self.assertEqual([], self.native.calls)

    def test_negative_cache_singleflight_and_restart(self):
        self.native.items = []
        adapter = idx.Catalog(self.native, self.path)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual([[]] * 16, list(pool.map(adapter.lookup, [TERM] * 16)))
        self.assertEqual([TERM], self.native.calls)
        self.native.items = [item(language="English", narrator="Julia", seasonNumber=2)]
        current = idx.Catalog(self.native, self.path).lookup(TERM)
        self.assertEqual(current, idx.Catalog(self.native, self.path).lookup(TERM))
        self.assertEqual("English", current[0].language)
        self.assertEqual([TERM, TERM], self.native.calls)

    def test_client_health_reuses_only_own_previously_verified_release(self):
        adapter = idx.Catalog(self.native, self.path)
        p = dict(client="chaptarr", scope="client-scope")

        def health(profile, **params):
            wire = idx.respond(dict(t="book", **params), profile, adapter.lookup, lambda *_: "http://local/nzb/1")
            return ET.fromstring(wire).findall("channel/item")

        # A cached private Listenarr search cannot appear in a different client's feed.
        idx.preview(dict(q=TERM), dict(client="listenarr", scope="personal"), adapter.lookup)
        self.assertFalse(health(p))
        idx.preview(dict(q=TERM), p, adapter.lookup)
        self.assertEqual(1, len(health(p, cat="3030")))
        for change in (dict(client="readarr"), dict(scope="rotated"), dict(client="listenarr"),
                       dict(dramas=False), dict(approved_series=["Unrelated"])):
            self.assertFalse(health(dict(p, **change)))
        self.assertFalse(health(p, cat="7020"))
        self.assertFalse(health(p, offset="1"))
        self.assertEqual(1, len(self.native.calls))

    def test_direct_and_unverified_lookups_never_seed_an_empty_feed(self):
        adapter = idx.Catalog(self.native, self.path)
        p = dict(client="prowlarr", scope="unique")
        idx.preview(dict(q="https://tidal.com/album/116"), p, adapter.lookup)
        self.assertEqual([], adapter.recent("prowlarr", "unique"))
        self.native.items = [item(51, title="Folge 51: Ein neues Geschenk")]
        self.native.items[0].pop("allowStreaming")
        idx.preview(dict(q="Benjamin Blümchen Folge 51 Ein neues Geschenk"), p, adapter.lookup)
        self.assertEqual([], adapter.recent("prowlarr", "unique"))

    def test_tidal_album_url_has_no_authority_and_requires_spoken_proof(self):
        adapter = idx.Catalog(self.native, self.path)
        for link in ("http://tidal.com/album/116", "https://evil@tidal.com/album/116",
                     "https://tidal.com:8080/album/116", "https://tidal.com/album/-1",
                     "https://evil.test/?https://tidal.com/album/116"):
            self.assertEqual([], adapter.lookup(link))
        self.assertEqual([], self.native.calls)
        for i, row in enumerate((item(112, title="Vol 112"), item(113, allowStreaming=False),
                                 item(114, title="Meine Songs"), item(116))):
            self.native.items = [row]
            self.assertEqual([], adapter.lookup(f"https://tidal.com/album/{112+i}"))
        self.assertEqual("116", adapter.lookup("https://listen.tidal.com/browse/album/a-title/116?ignored=yes")[0].album_id)
        self.assertEqual(["112", "113", "114", "115", "116"], self.native.calls)

    def test_metadata_transport_only(self):
        seen = []

        def get(path):
            seen.append(urlsplit(path))
            return self.native.search("fixture")
        self.assertEqual(self.native.items, idx.fetch_albums("ab & cd", get, "AT"))
        self.assertEqual("/proxy/tidal/v2/search", seen[0].path)
        self.assertEqual(["ab & cd"], parse_qs(seen[0].query)["query"])
        self.assertEqual(["AT"], parse_qs(seen[0].query)["countryCode"])
        with self.assertRaises(OSError):
            idx.fetch_albums(TERM, lambda _: b'{"error":"x"}')

    def test_old_feed_namespace_unaffected_by_lidarr(self):
        original = catalog.parse_album(item(), TERM)
        document = catalog.feed("http://local", [(original, "test")])
        self.assertIn(b"xmlns:newznab=", document)
        self.assertIsNotNone(ET.fromstring(document).find("channel/item/n:attr", NS))
