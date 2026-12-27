"""Pure excerpts from Lidarr Cleaner. Source ranges and commit in sources.json. GPLv3."""
import difflib
import re
import unicodedata

# Words in release names that describe the file format, not the album
# (e.g. "Kid A [FLAC 24bit WEB]"). Removed before comparing titles.
_FORMAT_TOKENS = re.compile(
    r"\b(flac|mp3|aac|alac|ogg|320|256|v0|v2|vbr|cbr|24bit|16bit|24 bit|16 bit|24 ?- ?96|24 ?- ?48|24 ?- ?192|"
    r"lossless|web|webrip|web-dl|cdrip|cd rip|cd|hi-res|hires)\b",
    re.IGNORECASE,
)


_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")


def strip_accents(text: str) -> str:
    """'Beyoncé' -> 'Beyonce'."""
    normalized = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")


def normalize(text: str) -> str:
    """Lowercase, accent-free, '&' -> 'and', punctuation removed, single spaces."""
    t = strip_accents(text).lower().replace("&", " and ")
    t = re.sub(r"[_.]+", " ", t)
    t = re.sub(r"[^a-z0-9 ]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def flatten(text: str) -> str:
    """normalize() with all spaces removed."""
    return normalize(text).replace(" ", "")


def artist_key(name: str) -> str:
    """Comparison key for artist names: ignores a leading 'The'."""
    n = normalize(name)
    return n[4:] if n.startswith("the ") else n


def clean_album_text(text: str) -> str:
    """Removes bracketed tags, format tokens and a trailing year from a release name."""
    original = text or ""
    t = _BRACKETS.sub(" ", original)
    t = re.sub(r"[_]+", " ", t)
    t = _FORMAT_TOKENS.sub(" ", t)
    t = re.sub(r"[\s\-]+((19|20)\d{2})\s*$", " ", t)  # trailing " - 2019" / " 2019"
    t = normalize(t)
    return t if t else normalize(original)


def similarity(a: str, b: str) -> float:
    """Best ratio between the raw-normalized and tag-cleaned versions of two titles."""
    pairs = [(normalize(a), normalize(b)), (clean_album_text(a), clean_album_text(b))]
    return max((difflib.SequenceMatcher(None, x, y).ratio() for x, y in pairs if x and y), default=0.0)


def split_candidates(title: str) -> list:
    """Every plausible (artist, album) split of a folder/release title, best guesses first.

    'Jay-Z - The Blueprint' -> [('Jay-Z', 'The Blueprint'), ('Jay', 'Z - The Blueprint'), ...]
    The caller tries each split until the artist part matches a known Lidarr artist.
    """
    out = []
    for sep in (" - ", " – ", " — "):
        idx = title.find(sep)
        while idx != -1:
            out.append((title[:idx].strip(), title[idx + len(sep):].strip()))
            idx = title.find(sep, idx + 1)
    for m in re.finditer(r"-", title):  # scene style 'Artist-Album-WEB-2019-GRP'
        out.append((title[:m.start()].strip(" _."), title[m.end():].strip(" _.")))
    seen, uniq = set(), []
    for a, b in out:
        if a and b and (a, b) not in seen:
            seen.add((a, b))
            uniq.append((a, b))
    return uniq
