from unittest import TestCase
from unittest.mock import patch

import discovery25_spotify as match
import music_discovery
import test_music_transfer22 as original


class Spotify(TestCase):
    def setUp(self):
        c = self.case = original.Transfers()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.invoke = c.invoke
        c.enable("youtube", "spotify")
        self.profile = {
            "source": "spotify",
            "spotify_tracks": 20,
            "spotify_years": 2,
            "spotify_attempts": 2,
            "spotify_fuzzy": False,
            "spotify_limit": 13,
        }
        self.row = {
            "type": "album",
            "name": "MY-Album",
            "id": "a",
            "artists": [{"name": "Rock & Pop"}],
            "release_date": "2000-01-01",
            "total_tracks": 10,
        }

    def test_paginated_search_and_settings(self):
        for key, v in (
            ("spotify_tracks", 51),
            ("spotify_attempts", 0),
            ("spotify_years", 51),
            ("spotify_limit", 55),
            ("spotify_fuzzy", 0),
        ):
            with self.assertRaises(ValueError):
                self.invoke("save", **dict(self.profile, **{key: v}))
        result = self.invoke("save", **self.profile)
        self.assertEqual(result["sources"]["spotify"]["options"]["spotify_years"], 2)

        def pages(url, params, *args):
            return {
                "albums": {
                    "items": [
                        dict(self.row, id=str(params.get("offset", 0) + n)) for n in range(params["limit"])
                    ],
                    "next": "https://untrusted",
                }
            }

        with patch.object(music_discovery, "request", side_effect=pages) as req:
            rows = self.invoke("fetch", source="spotify", mode="album", query="Music", limit=50)["rows"]
            self.assertEqual(len(rows), 13)
            self.assertTrue(
                all(call.args[0] == "https://api.spotify.com/v1/search" for call in req.call_args_list)
            )
            self.assertEqual(req.call_args_list[1].args[1]["offset"], 10)

    def test_explicit_cross_catalogue(self):
        self.invoke("save", **self.profile)
        with patch.object(music_discovery, "request", return_value={"albums": {"items": [self.row]}}):
            result = self.invoke("fetch", source="spotify", mode="album", query="Music", limit=50)
        args = {"batch": result["batch"], "ids": [result["rows"][0]["id"]]}

        def read(url, params, headers):
            self.assertEqual(params["maxResults"], 2)
            if url.endswith("/search"):
                return {"items": [{"id": {"playlistId": key}} for key in ["p1", "p2", "p3"]]}
            self.assertEqual(params["id"], "p1,p2")
            return {
                "items": [
                    {
                        "id": key,
                        "contentDetails": {"itemCount": tracks},
                        "snippet": {
                            "title": "My_Album",
                            "channelTitle": "Rock and Pop - Topic",
                            "publishedAt": "2002",
                        },
                    }
                    for key, tracks in (("p1", 12), ("p2", 13))
                ]
            }

        with patch.object(match, "request", side_effect=read) as remote:
            with self.assertRaises(ValueError):
                self.invoke("spotify_compare", **args)
            remote.assert_not_called()
            r = self.invoke("spotify_compare", **args, consent=True)
            self.assertEqual([x["ref"] for x in r["rows"]], ["p1"])
            self.assertNotIn("test-secret", str(r))
            self.assertEqual(r["attempted"], 2)

    def test_boundaries(self):
        row = {"title": "Record", "artist": "Group", "release_date": 2011, "tracks": 10}
        for data, expected in [
            ({"title": "Record deluxe"}, True),
            ({"release_date": 2014}, False),
            ({"tracks": 8}, True),
            ({"tracks": 7}, False),
        ]:
            self.assertEqual(match.valid(row, dict(row, **data), match.DEFAULT), expected)
        self.assertFalse(
            match.valid(row, dict(row, title="Record deluxe"), dict(match.DEFAULT, spotify_fuzzy=False))
        )
