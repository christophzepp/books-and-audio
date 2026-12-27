import unittest
from unittest.mock import patch

import discovery24 as studio
import discovery25_vectors as vectors
from test_music_discovery import ALBUM, ARTIST


class Db:
    def __init__(self):
        self.stored = {}

    def put(self, key, value):
        self.stored[key] = value

    def get(self, key, default=None):
        return self.stored.get(key, default)


class VectorCases(unittest.TestCase):
    def setUp(self):
        self.ctx = {"media_allowed": lambda: True, "unseal": lambda _: "token"}
        self.p = {"url": "https://owner", "scope": "artists", "secret": "sealed"}
        self.rows = [
            {
                "id": vectors.point(ident),
                "payload": {
                    "artist_name": artist,
                    "musicbrainz_id": ident,
                    "managed_by": "books-and-audio",
                    "is_monitored_lidarr": True,
                },
            }
            for ident, artist in [(ARTIST, "A"), (ALBUM, "B")]
        ]
        self.db = Db()

    def test_retire_no_foreign_points(self):
        vectors.remember(self.db, self.p, [ARTIST, ALBUM])
        with (
            patch.object(vectors, "request", return_value={"result": [self.rows[1]]}) as req,
            self.assertRaises(ValueError),
        ):
            vectors.retire(self.db, self.ctx, self.p, "base", {}, [ALBUM])
        self.assertEqual(req.call_count, 1)
        with patch.object(
            vectors, "request", side_effect=[{"result": [self.rows[0]]}, {"result": {"status": "completed"}}]
        ) as req:
            self.assertEqual(
                vectors.retire(self.db, self.ctx, self.p, "base", {}, [ALBUM]), {"retired": 1, "left": 0}
            )
            self.assertEqual(req.call_args.kwargs["data"]["payload"], {"is_monitored_lidarr": False})
            self.assertEqual(self.db.get(vectors.namespace(self.p)), [ALBUM])

    def test_only_owned_points_used(self):
        data = {"result": {"points": self.rows}}
        self.rows[0]["payload"]["managed_by"] = "other"
        with patch.object(vectors, "request", return_value=data) as req:
            choices = vectors.neighbours(self.ctx, self.p, [("A", [], ARTIST)], "A")
            self.assertEqual(choices, [{"name": "B"}])
            self.assertEqual(req.call_args.kwargs["data"]["query"], vectors.point(ARTIST))

    def test_plex_m3u(self):
        rows = [{"artist": "Artist", "title": "Song", "album": "Record", "ref": str(i)} for i in [3, 4]]
        self.db.put("discovery", {"plex": dict(self.p, scope="1")})
        track = {
            "type": "track",
            "ratingKey": 3,
            "title": "Song",
            "grandparentTitle": "Artist",
            "parentTitle": "Record",
            "librarySectionID": 1,
            "Media": [{"Part": [{"file": "/music/test.flac"}]}],
        }
        with patch.object(vectors, "request", return_value={"MediaContainer": {"Metadata": [track]}}):
            res = vectors.export(self.db, self.ctx, {"rows": rows, "config": {"name": "Rock"}})
            self.assertEqual(
                res["content"],
                "#EXTM3U\n#PLAYLIST:Rock\n#EXTINF:-1,Artist - Song\n/music/test.flac\n#EXTINF:-1,Artist - Song\n",
            )
            self.assertEqual(res["missing"], 1)
            track["grandparentTitle"] = "Unrelated"
            with self.assertRaises(ValueError):
                vectors.export(self.db, self.ctx, {"rows": rows, "config": {"name": "Rock"}})

    def test_release_group_pages(self):
        with (
            patch.object(studio.time, "sleep"),
            patch.object(
                studio,
                "request",
                side_effect=[
                    {"release-group-count": 101, "release-groups": [{"first-release-date": "2020"}] * 100},
                    {
                        "release-group-count": 101,
                        "release-group-offset": 100,
                        "release-groups": [{"first-release-date": "2025"}],
                    },
                ],
            ),
        ):
            self.assertEqual(studio.latest_release(self.ctx, ARTIST), "2025")
