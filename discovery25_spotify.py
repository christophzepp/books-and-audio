"""Album comparison from Tubifarry's SpotifyToYouTubeEnricher.cs.

Port of IsAlbumMatch, IsTrackCountValid, NormalizeString and AreNamesSimilar
with its original thresholds. Use the existing authenticated YouTube Data API
for playlist metadata only. No stream requests, cookies or automated imports.
"""

import html
import re
from difflib import SequenceMatcher

from music22 import require_window
from music_audio import Review
from music_lidarr import request

DEFAULT = {
    "spotify_attempts": 7,
    "spotify_tracks": 20,
    "spotify_years": 2,
    "spotify_fuzzy": True,
    "spotify_limit": 20,
}


def settings(data):
    cfg = {k: data.get(k, v) for k, v in DEFAULT.items()}
    for key, lo, hi in [
        ("spotify_limit", 1, 50),
        ("spotify_attempts", 1, 20),
        ("spotify_tracks", 0, 50),
        ("spotify_years", 0, 50),
    ]:
        if type(cfg[key]) is not int or not lo <= cfg[key] <= hi:
            raise Review("Spotify-Abgleich prüfen · " + key)
    if type(cfg["spotify_fuzzy"]) is not bool:
        raise Review("Ähnlichkeit für Spotify prüfen")
    return cfg


def normalize(name):
    return " ".join(
        html.unescape(str(name or "")[:240])
        .lower()
        .replace("&", "and")
        .replace("-", " ")
        .replace("_", " ")
        .split()
    )


def similar(left, right, fuzzy):
    a, b = normalize(left), normalize(right)
    if not a or not b:
        return False
    if not fuzzy:
        return a == b
    if len(a) > len(b):
        a, b = b, a

    def ratio(x, y):
        return SequenceMatcher(None, x, y).ratio()

    if ratio(a, b) >= 0.8:
        return True
    sa, sb = set(a.split()), set(b.split())
    common = sorted(sa & sb)
    if common:
        both = " ".join(common)
        t1 = " ".join(common + sorted(sa - sb))
        t2 = " ".join(common + sorted(sb - sa))
        if max(ratio(t1, t2), ratio(t1, both), ratio(t2, both)) >= 0.85:
            return True
    for block in SequenceMatcher(None, a, b).get_matching_blocks():
        start = max(0, block.b - block.a)
        if ratio(a, b[start : start + len(a)]) >= 0.85:
            return True
    return False


def year(value):
    match = re.match(r"^([12][0-9]{3})", str(value or ""))
    return int(match[1]) if match else 0


def count(n):
    return n if type(n) is int and 0 < n <= 10000 else 0


def valid(source, other, cfg):
    if not similar(source["title"], other["title"], cfg["spotify_fuzzy"]):
        return False
    if (
        source.get("artist")
        and other.get("artist")
        and not similar(source["artist"], other["artist"], cfg["spotify_fuzzy"])
    ):
        return False
    ours, theirs = year(source.get("release_date")), year(other.get("release_date"))
    if ours and theirs and abs(ours - theirs) > cfg["spotify_years"]:
        return False
    left, right = count(source.get("tracks")), count(other.get("tracks"))
    return not left or not right or abs(left - right) * 100 <= cfg["spotify_tracks"] * left


def search(mode, query, cfg, read, limit):
    maximum = min(limit, cfg.get("spotify_limit", 20))
    for offset in range(0, maximum, 10):
        params = {"type": mode, "q": query, "limit": min(maximum - offset, 10)}
        if offset:
            params["offset"] = offset
        page = read("/v1/search", params)[mode + "s"]
        rows = page["items"]
        yield from rows[: params["limit"]]
        if len(rows) < params["limit"] or not page.get("next"):
            break


def compare(db, ctx, p):
    from music_discovery import SAFE, SOURCES, selection

    source, rows = selection(db, p)
    profiles = db.get("discovery")
    target = profiles.get("youtube", {})
    if (
        source != "spotify"
        or len(rows) != 1
        or rows[0]["kind"] != "album"
        or not target
        or not db.config["recommendations"]
        or p.get("consent") is not True
    ):
        raise Review("Ein Spotify-Album wählen, YouTube einrichten und Weitergabe bestätigen")
    original = rows[0]
    cfg = settings(profiles[source])
    amount = cfg["spotify_attempts"]

    def read(path, params):
        require_window(ctx)
        return request(
            SOURCES["youtube"][1] + "/youtube/v3/" + path,
            {"key": ctx["unseal"](target["secret"]), **params},
            {"Accept": "application/json"},
        )

    q = " ".join([original["artist"], original["title"]])
    hits = read("search", {"part": "snippet", "type": "playlist", "q": q, "maxResults": amount})["items"]
    keys = []
    for hit in hits[:amount]:
        key = hit.get("id", {}).get("playlistId")
        if isinstance(key, str) and SAFE.fullmatch(key) and key not in keys:
            keys.append(key)
    matches = []
    if keys:
        response = read(
            "playlists", {"part": "snippet,contentDetails", "id": ",".join(keys), "maxResults": len(keys)}
        )
        by_id = {}
        for result in response["items"][:amount]:
            if result["id"] not in keys:
                continue
            if result["id"] in by_id:
                raise Review("Doppelte Playlist-Kennung")
            snippet = result["snippet"]
            title = html.unescape(snippet["title"])[:240]
            channel = html.unescape(snippet["channelTitle"])[:160]
            row = {
                "title": title,
                "artist": re.sub(r"\s+- Topic$", "", channel, flags=re.IGNORECASE),
                "ref": result["id"],
                "release_date": year(snippet.get("publishedAt")),
                "tracks": count(result["contentDetails"].get("itemCount")),
            }
            if valid(original, row, cfg):
                row["complete"] = bool(
                    row["artist"]
                    and row["tracks"]
                    and count(original.get("tracks"))
                    and row["release_date"]
                    and year(original.get("release_date"))
                )
                by_id[result["id"]] = row
        matches = [by_id[k] for k in keys if k in by_id]
    return {
        "rows": matches,
        "attempted": len(keys),
        "year": year(original.get("release_date")),
        "tracks": count(original.get("tracks")),
    }
