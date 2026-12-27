"""Shared rules: quality ranking, Lidarr rejection texts and the content filters.
Version: 26.12.3.0   (format: YY.MM.feature.fix)

Used by main.py (album folders) and loose_tracks.py (single songs) so both
judge quality and filters the same way.

CONTENT FILTERS
---------------
Each filter category has a command-line flag. A flag means "don't import these";
-d (delete) or -f (move to failed_imports) says what happens to them instead.

    -l  records       vinyl / LP / 2LP / wax rips, "Side A" style tracks
    -i  instrumental  explicit instrumental versions only (not instrumental genres)
    -k  karaoke       karaoke, backing tracks, cover versions, tributes
    -r  remix         remixes and "(Club Mix)" style alternate mixes

To catch more words, edit the lists below (or add words in config.json:
VINYL_RELEASE_TAGS adds to records, FORBIDDEN_RELEASE_TAGS adds to karaoke).
"""

__version__ = "26.12.3.0"

import re

# Quality ladder: higher number = better. Names match Lidarr's quality names (lowercase).
# A new file only counts as an upgrade if its number is higher than the existing file's.
QUALITY_RANKS = {
    "unknown": 0, "mp3-8": 1, "mp3-16": 2, "mp3-24": 3, "mp3-32": 4, "mp3-40": 5,
    "mp3-48": 6, "mp3-56": 7, "mp3-64": 8, "mp3-80": 9, "mp3-96": 10, "mp3-112": 11,
    "mp3-128": 12, "ogg vorbis q5": 13, "mp3-160": 14, "mp3-192": 15, "ogg vorbis q6": 16,
    "aac-192": 17, "wma": 18, "mp3-224": 19, "ogg vorbis q7": 20, "mp3-vbr-v2": 21,
    "mp3-256": 22, "ogg vorbis q8": 23, "aac-256": 24, "mp3-vbr-v0": 25, "aac-vbr": 26,
    "aac-320": 27, "mp3-320": 28, "ogg vorbis q9": 29, "ogg vorbis q10": 30, "flac": 31,
    "alac": 32, "ape": 33, "wavpack": 34, "flac 24bit": 35, "alac 24bit": 36, "wav": 37,
}

# Lidarr rejection texts (copied from Lidarr's source, TrackImport/Specifications).
# DUPLICATE_MARKERS: Lidarr thinks the song already exists -> run the quality comparison.
# HARD_BLOCK_MARKERS: problems forcing an import can't fix -> never import.
# SCORE_PATTERN: pulls the score out of "... not close enough: 62.3% vs 80%" (the first number).
DUPLICATE_MARKERS = ("not an upgrade", "already imported", "has fewer tracks than existing",
                     "contains more tracks than this file")
HARD_BLOCK_MARKERS = ("still being unpacked", "not enough free space", "not in a root folder",
                      "unable to parse file", "unexpected error processing file")
SCORE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*vs")


# ==============================================================================
# --- CONTENT FILTER CATEGORIES ---
# ==============================================================================
# words    : whole words/phrases (so "lp" doesn't match "help")
# patterns : extra regular expressions
# track_patterns : only checked against individual file names (not folder names)
# note     : the explanation shown under the checkbox in the web UI
#
# LET-THROUGH lists (the "More options" in Settings) are phrases removed BEFORE matching,
# so they never trigger the filter. They live in config.json so users can change them:
#   REMIX_LET_THROUGH    bracketed mixes that are the normal recording, e.g. "(Radio Mix)".
#                        A * matches anything: "original * mix" = "(Original Radio Mix)" etc.
#   RECORDS_LET_THROUGH  normal track versions that contain "LP", e.g. "LP Version".
# EXTRA WORDS lists add the user's own words to a category (see CONFIG_WORD_LISTS).
FILTERS = {
    "records": {
        "flag": "l", "label": "Record/vinyl rip",
        "note": "Vinyl, LP, 2LP, 12-inch, wax rips and 'Side A' tracks. Let through: 'LP Version', 'LP Edit' (More options).",
        "words": ["vinyl", "lp", "vnl", "wax"],
        "patterns": [r"\b\d+\s?lp\b"],                       # 2LP, 3LP, 12LP, "12 LP" box sets
        "track_patterns": [r"\bside\s*[0-9a-d]\b"],          # "Side A - 01", "Side 2"
    },
    "instrumental": {
        "flag": "i", "label": "Instrumental version",
        "note": "Only releases or songs labelled as the instrumental version: '(Instrumental)', '(Inst.)', "
                "'Instrumental Version'. Soundtracks and classical music are not affected.",
        # Only explicit "this is the instrumental version" markers. A soundtrack or a
        # classical album is instrumental music, but it isn't labelled like this.
        "words": ["instrumental version", "instrumental mix"],
        "patterns": [r"[\(\[]\s*instrumental\s*[\)\]]",       # (Instrumental) [Instrumental]
                     r"[\(\[]\s*inst\.?\s*[\)\]]",            # (Inst) (Inst.)
                     r"\s-\s*instrumental\s*$"],              # "Song - Instrumental"
        "track_patterns": [],
    },
    "karaoke": {
        "flag": "k", "label": "Karaoke/cover",
        "note": "Karaoke, backing tracks, cover versions and tribute releases (Zoom Karaoke, Sunfly...).",
        "words": ["karaoke", "backing track", "cover version", "tribute to", "zoom karaoke", "sunfly"],
        "patterns": [],
        "track_patterns": [],
    },
    "remix": {
        "flag": "r", "label": "Remix",
        "note": "Remix, Rmx, and mixes like (Club Mix), (Extended Mix), (Dub Mix), (Early Mono Mix). "
                "Let through: (Radio Mix), (Original … Mix), (Album/Single/Mono/Stereo Mix) (More options).",
        "words": ["remix", "remixes", "remixed", "rmx"],
        # "(Club Mix)", "[Extended Dub Mix]" ... any bracketed "... Mix"
        "patterns": [r"[\(\[][^\)\]]*\bmix\s*[\)\]]"],
        "track_patterns": [],
    },
    "singles": {
        "flag": "g", "label": "Single",
        "note": "Any single: releases named as singles (-SINGLE-, CDS, Maxi-Single), downloads of only "
                "1-2 songs (SINGLES_MAX_TRACKS), and songs that would only go onto a release Lidarr lists "
                "as a Single. In bigger downloads, songs still go onto their studio album or a compilation, "
                "never onto a single.",
        "words": ["maxi single", "maxi-single", "cd single"],
        # Scene-style tags: "Artist-Title-SINGLE-WEB-2017", "-CDS-", "-CDM-", and "(Single)" / "[Single]"
        "patterns": [r"(^|[-_.\s])(single|cds|cdm)(?=[-_.]|$)", r"[\(\[]\s*single\s*[\)\]]"],
        "track_patterns": [],
    },
}

# Command-line letter -> category name, e.g. "k" -> "karaoke"
FLAG_TO_FILTER = {spec["flag"]: name for name, spec in FILTERS.items()}

# Extra words from config.json are added to these categories
CONFIG_WORD_LISTS = {"records": "VINYL_RELEASE_TAGS", "karaoke": "FORBIDDEN_RELEASE_TAGS",
                     "remix": "REMIX_EXTRA_WORDS", "instrumental": "INSTRUMENTAL_EXTRA_WORDS",
                     "singles": "SINGLES_EXTRA_WORDS"}

# Let-through defaults (also the "Reset to defaults" values in the web UI)
DEFAULT_REMIX_LET_THROUGH = ["radio mix", "album mix", "single mix", "lp mix", "stereo mix", "mono mix",
                             "original * mix"]
DEFAULT_RECORDS_LET_THROUGH = ["lp version", "lp edit", "lp mix", "lp remaster", "lp single", "lp track"]
LET_THROUGH_KEYS = {"remix": "REMIX_LET_THROUGH", "records": "RECORDS_LET_THROUGH"}
LET_THROUGH_DEFAULTS = {"remix": DEFAULT_REMIX_LET_THROUGH, "records": DEFAULT_RECORDS_LET_THROUGH}


def as_list(value) -> list:
    """A config list given as a JSON list or as "a, b, c" text -> clean lower-case list."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    return [str(i).strip().lower() for i in items if str(i).strip()]


def _phrase_regex(phrase: str, bracketed: bool) -> str:
    """A let-through phrase as a regex. Spaces also match '-'; '*' matches anything inside the brackets."""
    parts = [re.escape(p) for p in phrase.split("*")]
    body = r"[^\)\]]*".join(parts)
    body = body.replace(r"\ ", r"[\s-]+")
    if bracketed:
        return r"[\(\[]\s*" + body + r"\s*[\)\]]"
    return r"\b" + body + r"\b"


def _ignores(name: str, config: dict) -> list:
    """Regexes for the category's let-through phrases (from config.json, or the defaults)."""
    key = LET_THROUGH_KEYS.get(name)
    if not key:
        return []
    phrases = config.get(key)
    phrases = LET_THROUGH_DEFAULTS[name] if phrases is None else as_list(phrases)
    # Remix let-throughs only count as a whole bracketed mix: "(Radio Mix)", not "(Midnight Radio Mix)"
    return [_phrase_regex(p, bracketed=(name == "remix")) for p in phrases]


def quality_rank(name: str) -> int:
    """Rank of a Lidarr quality name ('FLAC' -> 31). Unknown names rank 0 (never an upgrade)."""
    return QUALITY_RANKS.get((name or "").lower().strip(), 0)


def tag_regex(tags) -> re.Pattern:
    """One whole-word regex for a list of words/phrases (so 'lp' doesn't match 'help')."""
    tags = [re.escape(t.lower()) for t in tags if t]
    return re.compile(r"\b(" + "|".join(tags) + r")\b") if tags else re.compile(r"(?!x)x")


def _category_words(name: str, config: dict) -> list:
    """Built-in words for a category plus any extra words from config.json."""
    words = list(FILTERS[name]["words"])
    extra_key = CONFIG_WORD_LISTS.get(name)
    if extra_key:
        for w in as_list(config.get(extra_key, [])):
            # "instrumental version" used to live in the karaoke list; it has its own filter now
            if w and w not in words and not (name == "karaoke" and "instrumental" in w):
                words.append(w)
    return words


def filter_hit(text: str, config: dict, track: bool = False):
    """Which active filter (if any) this release/folder/file name falls under.

    config["ACTIVE_FILTERS"] is the set of categories switched on for this run
    (from the -l/-i/-k/-r/-g flags, or DEFAULT_FILTERS in config.json).
    track=True also checks the file-name-only patterns (e.g. "Side A").
    Returns the category name, e.g. "remix", or None.
    """
    lowered = (text or "").lower()
    for name in config.get("ACTIVE_FILTERS", ()):
        spec = FILTERS[name]
        cleaned = lowered
        for pat in _ignores(name, config):
            cleaned = re.sub(pat, " ", cleaned)
        if tag_regex(_category_words(name, config)).search(cleaned):
            return name
        pats = spec["patterns"] + (spec["track_patterns"] if track else [])
        if any(re.search(p, cleaned) for p in pats):
            return name
    return None


def filter_label(name: str) -> str:
    """Human-readable name of a filter category for logs and the report."""
    return FILTERS.get(name, {}).get("label", name or "")
