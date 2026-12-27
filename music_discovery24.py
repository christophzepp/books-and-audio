"""Extra catalogue sources and per-account options for Books & Audio.
Source requests adapted from Tubifarry's ListenBrainzCreatedForPlaylist,
ListenBrainzPlaylist and ArrSoundtrackImport parser and request generators.
"""

import hashlib
import json
import re
import secrets

import requests

from music_audio import Review

MIXES = {
    "daily-jams": "Daily Jams",
    "weekly-jams": "Weekly Jams",
    "weekly-exploration": "Weekly Exploration",
    "weekly-new": "Weekly New",
    "monthly-exploration": "Monthly Exploration",
}


def playlist_ids(identifier):
    from music_discovery import MBID

    pieces = [x.strip() for x in identifier.split(",")]
    if (
        not 1 <= len(pieces) <= 4
        or len(set(pieces)) != len(pieces)
        or not all(MBID.fullmatch(x) for x in pieces)
    ):
        raise Review("Eine bis vier Playlist-MBIDs durch Kommas trennen")
    return pieces


def jams(query, mode, limit, read, item):
    from music_discovery import MBID, SAFE

    if mode == "default":
        ids = playlist_ids(query)
    else:
        if not SAFE.fullmatch(query):
            raise Review("Benutzername statt Adresse angeben")
        playlists = read("/1/user/" + query + "/playlists/createdfor", {"count": 25, "offset": 0})[
            "playlists"
        ]
        ids = []
        for info in playlists[:25]:
            playlist = info["playlist"]
            meta = (playlist.get("extension") or {}).get("https://musicbrainz.org/doc/jspf#playlist") or {}
            algorithm = (meta.get("additional_metadata") or {}).get("algorithm_metadata") or {}
            if algorithm.get("source_patch") != mode:
                continue
            mbid = playlist["identifier"].rstrip("/").split("/")[-1]
            if MBID.fullmatch(mbid):
                ids.append(mbid)
                break
    for mbid in ids:
        result = read("/1/playlist/" + mbid, {"fetch_metadata": "true"})["playlist"]
        if result.get("identifier") and result["identifier"].rstrip("/").split("/")[-1] != mbid:
            raise Review("Abweichende Playlist-ID")
        for r in result.get("track", [])[:limit]:
            yield item(r.get("title"), r.get("creator"), r.get("album"))


def settings(key, endpoint, p):
    import discovery24_metadata as metadata
    from music_discovery import SAFE, text

    if key in metadata.CATALOGUES:
        return metadata.options(p)
    if key == "spotify":
        client = text(p.get("client", ""), 128, True)
        if client and not SAFE.fullmatch(client):
            raise Review("Spotify-Client-ID prüfen")
        import discovery25_spotify
        return {"client": client, **discovery25_spotify.settings(p)}
    if key=='dabmusic' and p.get('user'):
        user=text(p['user'],180)
        if not endpoint.startswith('https://') or not re.fullmatch(r'[^\s@]+@[^\s@]+',user):
            raise Review('HTTPS und DAB-E-Mail prüfen')
        return {'user':user}
    if key == "subsonic":
        user = text(p.get("user", ""), 120, True)
        auth = p.get("auth", "api")
        if (
            auth not in ("api", "token", "password")
            or auth != "api"
            and not (endpoint.startswith("https://") and user)
        ):
            raise Review("Für die Passwortanmeldung sind HTTPS und ein Benutzername erforderlich")
        return {"user": user, "auth": auth}
    if key in ("sonarr", "radarr"):
        ids = text(p.get("include", ""), 200, True)
        if ids and not all(re.fullmatch(r"[1-9]\d{0,8}", x.strip()) for x in ids.split(",")):
            raise Review("Tag-IDs durch Kommas trennen")
        from discovery25_scores import options
        return {"include": ids, "monitored": p.get("monitored") is True,**options(p)}
    return {}


def spotify(client, key):
    from music_discovery import text

    with requests.Session() as session:
        session.trust_env = False
        with session.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "client_credentials"},
            auth=(client, key),
            stream=True,
            allow_redirects=False,
            timeout=(4, 10),
        ) as r:
            if r.status_code != 200:
                raise Review("Spotify-App nicht bestätigt")
            data = bytearray()
            for chunk in r.iter_content(chunk_size=8192):
                if len(data) + len(chunk) > 8192:
                    raise Review("Spotify-Antwort zu groß")
                data.extend(chunk)
            response = json.loads(data)
            if response["token_type"].casefold() != "bearer":
                raise Review("Spotify-Zugriff prüfen")
            return text(response["access_token"], 4096)


def subsonic(cfg, token):
    params = {"v": "1.16.1", "c": "BooksAndAudio"}
    auth = cfg.get("auth", "api")
    if auth == "api":
        return dict(params, apiKey=token)
    if not cfg["url"].startswith("https://") or not cfg["user"]:
        raise Review("OpenSubsonic-Zugang prüfen")
    if auth == "password":
        return dict(params, u=cfg["user"], p="enc:" + token.encode("utf8").hex())
    if auth == "token":
        # The legacy Subsonic protocol mandates MD5(password + random salt).
        salt = secrets.token_hex(16)
        return dict(params, u=cfg["user"], s=salt, t=hashlib.md5((token + salt).encode("utf8")).hexdigest())
    raise Review("Unbekannte Anmeldung")


def soundtrack_allowed(row, cfg):
    if cfg.get("monitored") and row.get("monitored") is not True:
        return False
    required = {int(v.strip()) for v in cfg.get("include", "").split(",") if v.strip()}
    return not required or bool(required.intersection(row.get("tags", [])))
