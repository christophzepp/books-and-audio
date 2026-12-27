"""Reason grouping from Lidarr-Helper/lidarr-cleaner pipeline.py, see lidarr-cleaner-LICENSE."""
import re as _re

# Held reasons grouped into a handful of plain-language groups. Used by the web UI's Review
# (grouped list, "Why" filter, group buttons) and by the report (held sections grouped).
REASON_GROUPS = [
    # checked in this order: the first match wins
    ("leave", "Artist tagged 'leave alone' in Lidarr", r"leave[- ]alone tag"),
    ("noname", "Song has no readable name", r"no readable (song )?name"),
    ("mbid", "Tags point at an album in your library", r"musicbrainz id"),
    ("close", "Close match, not sure enough to import", r"close (mis)?match"),
    ("library", "Already in your library (Lidarr skipped the files)", r"already in library|lidarr skipped"),
    ("whole", "Whole album not in Lidarr (or another edition is selected)", r"whole album"),
    ("artist", "Artist not in Lidarr", r"artist .*not in lidarr|unknown artist"),
    ("gap", "No confident album match", r"metadata gap|no confident album match|unrecognized"),
    ("remix", "Remix (filter)", r"remix \(filter"),
    ("records", "Records / vinyl (filter)", r"record/vinyl|vinyl rip"),
    ("karaoke", "Karaoke / covers (filter)", r"karaoke"),
    ("instrumental", "Instrumental (filter)", r"instrumental version|instrumental \(filter"),
    ("singles", "Singles (filter)", r"single \(filter"),
    ("path", "Folder can't be reached", r"path mismatch|cannot locate"),
]


def reason_group(reason: str) -> tuple:
    """(key, label) of the group a held reason belongs to."""
    low = (reason or "").lower()
    for key, label, pattern in REASON_GROUPS:
        if _re.search(pattern, low):
            return key, label
    short = _re.sub(r"\d+(\.\d+)?%?", "N", (reason or "Other").split(" → ")[0]).strip()
    return "other:" + short.lower()[:60], short[:80] or "Other"


def display_reason(reason: str) -> str:
    """Older wording, updated for display ("Close mismatch, needs review" -> "Close match, ...")."""
    return _re.sub(r"(?i)close mismatch, needs review", "Close match, not sure enough to import", reason or "")
