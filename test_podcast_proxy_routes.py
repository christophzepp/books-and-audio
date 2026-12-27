"""A reviewed feed proxy may change the PinePods route, never the ABS item."""
import copy
import hashlib
import unittest

from podcast_sync import build_mapping, original_feed


PROXY = 'https://proxy.example/über?scope=private-marker&v=1'
ORIGINAL = 'https://publisher.example/show.rss'


def digest(url):
    return hashlib.sha256(url.encode('utf-8')).hexdigest()


def route(**changes):
    row = dict(library_id='library', podcast_id='show', proxy_sha256=digest(PROXY),
               original_feed=ORIGINAL)
    return {**row, **changes}


class PodcastProxyRoutes(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(abs_library_id='library', pinepods_enabled=True, feed_routes=[route()],
                        abs_root='/podcasts', jellyfin_root='/jellyfin', worker_root='/worker')

    def reject(self, routes, feed=PROXY):
        with self.assertRaises(ValueError) as error:
            original_feed(feed, 'show', dict(self.cfg, feed_routes=routes))
        for marker in ('private-marker', 'publisher.example', 'proxy.example', 'private-password'):
            self.assertNotIn(marker, str(error.exception))

    def test_only_explicitly_enabled_and_scoped_routes_apply(self):
        self.assertEqual(original_feed(PROXY, 'show', self.cfg), ORIGINAL)
        self.assertEqual(original_feed(PROXY, 'other', self.cfg), PROXY)
        self.assertEqual(original_feed(PROXY, 'show', dict(self.cfg, abs_library_id='other')), PROXY)
        for options in ({}, {'pinepods_enabled': True}, {'pinepods_enabled': True, 'feed_routes': []},
                        {'feed_routes': [route()]}, {'pinepods_enabled': False, 'feed_routes': [route()]},
                        {'pinepods_enabled': 1, 'feed_routes': [route()]}):
            with self.subTest(options=options):
                cfg = dict(abs_library_id='library', **options)
                self.assertEqual(original_feed(PROXY, 'show', cfg), PROXY)

    def test_independent_libraries_can_use_the_same_route(self):
        cfg = dict(self.cfg, feed_routes=[route(library_id='other'), route()])
        self.assertEqual(original_feed(PROXY, 'show', cfg), ORIGINAL)

    def test_exact_url_including_query_must_still_match(self):
        for changed in (PROXY.split('?')[0], PROXY.replace('v=1', 'v=2'), PROXY.replace('ü', '%C3%BC')):
            with self.subTest(feed=changed):
                self.reject([route()], changed)

    def test_invalid_fingerprint_or_schema(self):
        for value in (None, '', digest(PROXY).upper(), '0' * 63, 'x' * 64):
            with self.subTest(value=value):
                self.reject([route(proxy_sha256=value)])
        self.reject([route(unexpected=PROXY)])
        self.reject([{k: v for k, v in route().items() if k != 'original_feed'}])

    def test_ambiguous_routes_in_one_library_are_rejected(self):
        self.reject([route(), route(proxy_sha256=digest(PROXY + '2'), original_feed='https://other.example/rss')])
        self.reject([route(), route(podcast_id='another', original_feed='https://other.example/rss')])
        self.reject([route(), route(podcast_id='another', proxy_sha256=digest(PROXY + '2'))])

    def test_both_urls_must_be_web_feeds_without_embedded_credentials(self):
        for invalid in ('file:///feed', 'https:///missing-host', 'https://user:private-password@publisher.example/rss'):
            with self.subTest(url=invalid):
                self.reject([route(original_feed=invalid)])
                self.reject([route(proxy_sha256=digest(invalid))], invalid)
        cfg = dict(self.cfg, feed_routes=[route(original_feed='http://publisher.example/rss')])
        self.assertEqual(original_feed(PROXY, 'show', cfg), 'http://publisher.example/rss')

    def test_mapping_preserves_original_media_identity_and_abs_input(self):
        item = dict(id='show', libraryId='library', mediaType='podcast', path='/podcasts/show',
                    media={'metadata': {'feedUrl': ORIGINAL, 'title': 'Show'}})
        episode = dict(id='episode', libraryItemId='show', guid='stable-guid', title='Episode',
                       enclosure={'url': 'https://audio.example/episode.mp3'},
                       audioFile={'duration': 600, 'metadata': {
                           'path': '/podcasts/show/episode.mp3', 'size': 1000, 'mtimeMs': 123456}})
        baseline = build_mapping(item, episode, dict(self.cfg, feed_routes=[]))
        item['media']['metadata']['feedUrl'] = PROXY
        before = copy.deepcopy((item, episode, self.cfg))
        routed = build_mapping(item, episode, self.cfg)
        self.assertEqual((item, episode, self.cfg), before)
        self.assertNotIn('private-marker', repr(routed))
        for field in ('id', 'feed_url', 'abs_guid', 'enclosure_url', 'fingerprint', 'jf_path', 'worker_path'):
            self.assertEqual(routed[field], baseline[field], field)
        item['media']['metadata']['feedUrl'] = PROXY + '2'
        with self.assertRaises(ValueError):
            build_mapping(item, episode, self.cfg)
