"""Fixture-only native account and paginated RSS observations."""
from hashlib import sha256
import unittest
from unittest.mock import patch

from pinepods_client import PinepodsClient, RequestError
from rpodder_catalog27 import catalog, subscriptions


FEED = "https://example.test/rss?a=PRIVATE"
SECOND = "https://example.test/rss?a=2"
URL = "https://audio.test/track.mp3?id="


def digest(value):
    return sha256(value.encode()).hexdigest()


def key(ident, feed=FEED):
    return digest(feed), digest(URL + str(ident))


def row(ident, **overrides):
    return dict(Episodeid=ident, is_youtube=False, Episodeurl=URL + str(ident),
                Episodetitle="Test", Episodeduration=3600, Listenduration=30, Completed=False) | overrides


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.pine = PinepodsClient("https://podcasts.example", "reader", "fixture", api_key="fixture",
                                   server_version="0.9.2")
        self.addCleanup(self.pine.close)
        self.pine._request = self.request
        self.feeds = [dict(podcastid=3, feedurl=FEED), dict(podcastid=4, feedurl=SECOND)]
        self.rows = {3: [row(1)], 4: []}
        self.calls = []
        self.alter = None

    def request(self, method, path, *, native, params=None):
        self.assertEqual(method, "GET")
        self.assertIs(native, True)
        self.calls.append((path, params))
        if path == "/api/data/get_user":
            return dict(status="success", retrieved_id=5)
        if path == "/api/data/user_details_id/5":
            return dict(UserID=5, Username="reader")
        if path == "/api/data/return_pods/5":
            return dict(pods=self.feeds)
        self.assertEqual(path, "/api/data/podcast_episodes")
        self.assertEqual(params, dict(user_id=5, limit=200, podcast_id=params["podcast_id"],
                                      sort_by="date", sort_order="desc", filter="all", offset=params["offset"]))
        rows = self.rows[params["podcast_id"]]
        offset = params["offset"]
        report = dict(episodes=rows[offset:offset+200], total=len(rows))
        return self.alter(offset, report) if self.alter else report

    def capture(self, wanted=None):
        return catalog(self.pine, [digest(FEED)], wanted)

    def test_exact_subscription_intersection_without_media_or_episode_requests(self):
        self.feeds.append(dict(podcastid=6, feedurl="https://video.test/y", is_youtube=True))
        self.assertEqual(subscriptions(self.pine), {digest(FEED): FEED, digest(SECOND): SECOND})
        self.assertEqual(catalog(self.pine, iter([digest(FEED.lower())])), (0, {}))
        self.assertFalse(any(params for _, params in self.calls))
        self.feeds.extend(dict(podcastid=n, feedurl=FEED) for n in (7, 8))
        self.assertEqual(subscriptions(self.pine), {digest(SECOND): SECOND})
        self.assertEqual(self.capture(), (0, {}))

    def test_only_shared_feeds_paged_without_reading_individual_episodes(self):
        self.rows[3] = [row(i, Episodedescription="a" * 1000) for i in range(1, 472)]
        matched, result = self.capture()
        self.assertEqual((matched, len(result)), (1, 471))
        self.assertEqual(result[key(471)], dict(feed=FEED, episode=URL+"471", title="Test", duration=3600,
                                                position=30, completed=False, id=471))
        self.assertEqual([(p["podcast_id"], p["offset"]) for _, p in self.calls if p], [(3, 0), (3, 200), (3, 400)])

    def test_only_explicitly_requested_zeros_and_valid_states_are_reported(self):
        self.rows[3] = [row(1, Listenduration=None), row(2, Listenduration=0), row(3, Listenduration=4000),
                        row(4, Completed=True, Listenduration=None), row(5, Completed=True, Listenduration=4000),
                        row(6, Episodeurl=""), row(7, Episodeduration=None), row(8, Episodeduration=0),
                        row(9, is_youtube=True)]
        self.assertEqual(set(self.capture()[1]), {key(4), key(5)})
        _, observed = self.capture({key(1), key(2, SECOND), key(3), key(6), key(7), key(8), key(9)})
        self.assertEqual(set(observed), {key(1), key(4), key(5)})
        self.assertFalse(observed[key(1)]["completed"])
        self.assertEqual(observed[key(1)]["position"], 0)
        self.assertTrue(observed[key(4)]["completed"])
        self.assertEqual(observed[key(5)]["position"], 4000)

    def test_duplicates_even_late_or_without_progress_are_not_matches(self):
        self.rows[3] = [row(i) for i in range(1, 201)] + [row(201, Episodeurl=URL+"1", Listenduration=0),
                                                         row(202, Episodeurl=URL+"1")]
        self.rows[4] = [row(303, Episodeurl=URL+"1")]
        matched, observed = catalog(self.pine, subscriptions(self.pine))
        self.assertEqual(matched, 2)
        self.assertNotIn(key(1), observed)
        self.assertIn(key(1, SECOND), observed)
        self.assertEqual(len(observed), 200)

    def test_fail_closed_for_ambiguous_or_incomplete_state(self):
        missing_position = row(9)
        del missing_position["Listenduration"]
        for invalid in [row(1), row(2, Episodeurl="file:///PRIVATE"), row(3, Completed=1), row(4, Listenduration=True),
                        row(5, Listenduration=-3), row(6, Episodeduration=False), row(7, Episodeduration=3.5),
                        row(8, Listenduration=float("nan")), missing_position, row(10, podcastid=4),
                        row(11, feedurl=SECOND), row(12, is_youtube=""), row(13, Episodeid=True)]:
            self.rows[3] = [row(1), invalid]
            with self.subTest(invalid=invalid), self.assertRaises(RequestError) as error:
                self.capture()
            self.assertNotIn("PRIVATE", str(error.exception))

    def test_personal_account_and_inventory_required(self):
        self.pine._native_user_id = 1
        with self.assertRaises(RequestError):
            self.capture()
        self.assertFalse(self.calls)
        self.pine._native_user_id = 5
        for invalid in [dict(podcastid=7, userid=6, feedurl=FEED), dict(podcastid=3, feedurl=SECOND),
                        dict(podcastid=8, feedurl="not-an-address"), None]:
            self.feeds.append(invalid)
            with self.subTest(invalid=invalid), self.assertRaises(RequestError):
                self.capture()
            self.feeds.pop()

    def test_incomplete_pages_and_scope_changes_fail_without_partial_snapshots(self):
        self.rows[3] = [row(i) for i in range(1, 202)]
        for response in [dict(episodes=[], total=201), dict(episodes=[row(201)], total=202),
                         dict(episodes=[row(1)], total=201), dict(episodes=[row(201)], total=200), {}]:
            self.alter = lambda offset, data: response if offset else data
            with self.subTest(response=response), self.assertRaises(RequestError):
                self.capture()

        def move(offset, data):
            self.feeds[0]["feedurl"] = "https://moved.test/feed"
            return data

        self.alter = move
        with self.assertRaises(RequestError):
            self.capture()

    def test_total_limit_counts_unplayed_rows_across_feeds(self):
        self.rows[3] = [row(1, Listenduration=None)]
        self.rows[4] = [row(2), row(3)]
        with patch("rpodder_catalog27._LIMIT", 2), self.assertRaises(RequestError):
            catalog(self.pine, subscriptions(self.pine))

    def test_native_authorization_failure_propagates(self):
        def fail(offset, data):
            raise RequestError("PinePods: API request failed", 403)

        self.alter = fail
        with self.assertRaises(RequestError) as error:
            self.capture()
        self.assertEqual(error.exception.status, 403)
