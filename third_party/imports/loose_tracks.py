"""Pure excerpts from Lidarr Cleaner. Source ranges and commit in sources.json. GPLv3."""
import os
import re
from .lidarr_api import artist_key, similarity, strip_accents

# Placement order. Lower tier = preferred.
TIER_LABEL = {1: "Studio album", 2: "Single", 3: "Compilation"}
# Release types never used as a home for a loose song (different recordings / not music albums)
EXCLUDED_SECONDARY = {"live", "remix", "dj-mix", "mixtape/street", "demo", "interview", "spokenword",
                      "audiobook", "audio drama", "field recording"}
# Titles like "X (Deluxe Edition)" listed as their own album are treated as compilation tier
EDITION_WORDS = re.compile(r"\b(deluxe|expanded|anniversary|edition|bonus|special|collector'?s)\b")
SONG_TITLE_MIN = 0.85  # how similar a file's song title must be to a Lidarr track title (0-1)


def album_tier(album: dict):
    """1 = studio album, 2 = single, 3 = compilation / EP / separate deluxe / soundtrack, None = skip."""
    sec = set(album.get("secondaryTypes") or [])
    kind = album.get("albumType", "")
    if sec & EXCLUDED_SECONDARY:
        return None
    if kind == "album" and not sec and not EDITION_WORDS.search(album.get("title", "").lower()):
        return 1
    if kind == "single":
        return 2
    if kind in {"album", "ep"} or sec & {"compilation", "soundtrack"}:
        return 3
    return None


def parse_duration(value) -> float:
    """Seconds from a .NET TimeSpan string ('00:03:45.1230000') or a number."""
    if isinstance(value, (int, float)):
        return float(value)
    m = re.match(r"^(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)$", str(value or ""))
    if not m:
        return 0.0
    days, h, mi, sec = m.groups()
    return int(days or 0) * 86400 + int(h) * 3600 + int(mi) * 60 + float(sec)


def song_title(f: dict, artist_name: str) -> str:
    """The song's title: from the file's tags if present, otherwise from the file name.

    '03 - Radiohead - Creep.mp3' -> 'Creep'
    """
    tags = f.get("audioTags") or {}
    if tags.get("title"):
        return tags["title"]
    base = os.path.splitext(os.path.basename(f.get("path", "")))[0]
    base = re.sub(r"^\s*(\d{1,3}[\s._-]+)+", "", base)          # '01 - ', '1-03 '
    akey = artist_key(artist_name)
    parts = [p for p in re.split(r"\s+-\s+", base) if artist_key(p) != akey] or [base]
    title = " - ".join(parts)
    return re.sub(r"\s+w_\S.*$", "", title).strip()             # ' w_Sparks' style suffixes


def _words(text: str) -> list:
    """Words and numbers of a name; any other character separates them ("Pt-2" -> pt, 2)."""
    return re.findall(r"[a-z0-9]+", strip_accents(text or "").lower().replace("&", " and "))


def _numbers(words) -> set:
    """Numbers in a name, except 4-digit years ("16" counts, "2019" doesn't)."""
    return {w.lstrip("0") or "0" for w in words if w.isdigit() and not (len(w) == 4 and w[:2] in ("19", "20"))}


def same_name(folder_text: str, album_title: str) -> bool:
    """Does a folder name name this album? Every word of the title is in the folder name (or the
    two are 92%+ alike), AND they have exactly the same numbers - so "Spiral 16" never matches
    "Spiral 1" or "Spiral 19"."""
    fw, aw = _words(folder_text), _words(album_title)
    if not aw or _numbers(fw) != _numbers(aw):
        return False
    return set(aw) <= set(fw) or similarity(folder_text, album_title) >= 0.92
