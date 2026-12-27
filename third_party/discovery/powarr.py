"""Selected deterministic routines by ConniptionFit, Powarr fd876703ea12ba06e0500b33ff3db02fa99e5a9a.
See NOTICE.md. Storage, HTTP clients, match actions and UI are implemented in Books & Audio.
Annotations are deferred. The reference to llm_assist.music_title_checks is now local.
"""
from __future__ import annotations
import logging
import os
from collections import defaultdict
import math
import re
import unicodedata
from datetime import datetime, date, timedelta, timezone
from difflib import SequenceMatcher
from typing import Optional, Any

logger = logging.getLogger(__name__)


# scorer.py

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _as_dt(value) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    return None

def score_breakdown(item: dict, weights: ScoringWeights, *,
                    now: datetime | None = None, with_factors: bool = True) -> dict:
    """Per-factor 0–1 values + final 0–100 score (v0.31.0).

    Shared by `score_item` and deletion LLM `item_summary` so the explain prompt
    can cite concrete drivers instead of only the aggregate score.
    """
    factors: dict[str, float] = {}
    score = 0.0
    total_weight = 0.0
    # LIB-09 — both are for the bulk caller (preview_weight_change), which runs
    # this 300k+ times: `now` is hoisted so the clock is read once per run
    # instead of once per item, and `with_factors` skips building/rounding the
    # per-factor dict when only the final score is wanted. Parameters on the
    # one function rather than a second copy of the formula — the scoring
    # formula is a confirmation-gated surface and must have a single source.
    now = now or _utcnow()
    w = weights

    # --- Watch history factor ---
    if w.watch_history_weight > 0:
        total_weight += w.watch_history_weight
        watch_count = item.get("watch_count", 0) or 0
        last_watched = _as_dt(item.get("last_watched_at"))
        series_watched = bool(item.get("series_watched"))
        series_last = _as_dt(item.get("series_last_watched_at"))

        # Effective "household has engaged with this show/album"
        engaged = watch_count > 0 or series_watched
        effective_last = last_watched or series_last

        half_life = max(1.0, float(getattr(w, "watch_half_life_days", 365.0) or 365.0))

        if not engaged:
            # Truly untouched — never-watched boost (capped)
            factor = min(1.0 * w.never_watched_boost, 1.0)
        elif effective_last:
            days_since = max(0, (now - effective_last).days)
            # Smooth decay: 0 just after watch → approaches 1.0 over ~2× half-life
            factor = min(1.0 - math.exp(-days_since / half_life), 1.0)
        else:
            # Engaged but no usable timestamp
            factor = 0.35

        if with_factors:
            factors["watch"] = round(factor, 3)
        score += w.watch_history_weight * factor

    # --- File size factor (sqrt curve — large files still win, mid-size less extreme) ---
    if w.file_size_weight > 0:
        total_weight += w.file_size_weight
        file_size = item.get("file_size", 0) or 0
        max_bytes = w.max_size_gb_reference * 1024 ** 3
        if max_bytes > 0 and file_size > 0:
            linear = min(file_size / max_bytes, 1.0)
            factor = math.sqrt(linear)
        else:
            factor = 0.0
        if with_factors:
            factors["size"] = round(factor, 3)
        score += w.file_size_weight * factor

    # --- File age factor (older added_at = higher priority) ---
    if w.file_age_weight > 0:
        total_weight += w.file_age_weight
        added_at = _as_dt(item.get("added_at"))
        if added_at and w.max_age_days_reference > 0:
            days_old = max(0, (now - added_at).days)
            factor = min(days_old / w.max_age_days_reference, 1.0)
        else:
            factor = 0.0
        if with_factors:
            factors["age"] = round(factor, 3)
        score += w.file_age_weight * factor

    # --- Release date factor (older release = higher priority) ---
    if w.release_date_weight > 0:
        total_weight += w.release_date_weight
        release_date = _as_dt(item.get("release_date"))
        if release_date and w.max_release_age_years_reference > 0:
            years_old = max(0.0, (now - release_date).days / 365.0)
            factor = min(years_old / w.max_release_age_years_reference, 1.0)
        else:
            factor = 0.0
        if with_factors:
            factors["release"] = round(factor, 3)
        score += w.release_date_weight * factor

    total = round((score / total_weight) * 100, 2) if total_weight else 0.0
    return {"score": total, "factors": factors, "series_watched": bool(item.get("series_watched"))}


# discovery_ranker.py

def clean_tag(t: str) -> str:
    return " ".join((t or "").lower().replace("-", " ").replace("_", " ").split())

def tag_profile(seed_tags: dict[str, list[str]], seed_weights: dict[str, float]) -> dict[str, float]:
    """Your taste as {tag: 0..1}: each seed's tags weighted by how much you play it."""
    acc: dict[str, float] = {}
    for seed, tags in seed_tags.items():
        w = seed_weights.get(seed, 0.0)
        for rank, t in enumerate(tags[:6]):
            ct = clean_tag(t)
            if ct:
                acc[ct] = acc.get(ct, 0.0) + w / (1 + 0.25 * rank)
    top = max(acc.values(), default=0.0)
    return {t: v / top for t, v in acc.items()} if top > 0 else {}

def tag_fit(tags: list[str], profile: dict[str, float]) -> float | None:
    """How much of your taste's top-5 tag mass this artist covers, 0..1. None when
    either side has no tags (unknown is not the same as a bad fit)."""
    ct = [clean_tag(t) for t in tags[:5] if clean_tag(t)]
    if not ct or not profile:
        return None
    ideal = sum(sorted(profile.values(), reverse=True)[:5])
    if ideal <= 0:
        return None
    return max(0.0, min(1.0, sum(profile.get(t, 0.0) for t in ct) / ideal))

def shared_tags(tags: list[str], profile: dict[str, float], limit: int = 3) -> list[str]:
    ct = [clean_tag(t) for t in tags if clean_tag(t)]
    return sorted([t for t in ct if profile.get(t, 0) > 0.15], key=lambda t: -profile[t])[:limit]

def obscurity(listeners: int | None, ceiling: int) -> float | None:
    """1.0 for a tiny artist fading to 0 at the ceiling (default 1M listeners)."""
    if listeners is None:
        return None
    ref = ceiling if ceiling and ceiling > 0 else 1_000_000
    return max(0.0, 1.0 - math.log1p(max(listeners, 0)) / math.log1p(ref))

def parse_artist_release_date(s: str | None) -> datetime | None:
    if not s:
        return None
    for fmt, n in (("%Y-%m-%d", 10), ("%Y-%m", 7), ("%Y", 4)):
        try:
            return datetime.strptime(s[:n], fmt)
        except ValueError:
            continue
    return None

def freshness(release_date: str | None, window_days: int, now: datetime | None = None) -> float:
    """1.0 for a release today, fading to 0.5 at the window edge, 0 beyond it."""
    d = parse_artist_release_date(release_date)
    if d is None or window_days <= 0:
        return 0.0
    age = ((now or datetime.now(timezone.utc).replace(tzinfo=None)) - d).days
    if age < 0:
        age = 0  # a date this year with no month parses to Jan 1; do not treat as future
    return 0.0 if age > window_days else 1.0 - 0.5 * age / window_days

class FeedbackModel:
    """Soft preferences learned from More like this / Not for me."""

    def __init__(self) -> None:
        self.tag_w: dict[str, float] = {}
        self.seed_w: dict[str, float] = {}
        self.known: set[str] = set()

    def adjust(self, tags: list[str], seeds: list[str]) -> float:
        raw = sum(self.tag_w.get(clean_tag(t), 0.0) for t in tags[:5])
        raw += sum(self.seed_w.get(s, 0.0) for s in seeds[:3])
        return math.tanh(raw * 0.5)  # -1..1

def score_candidate(base: float, n_sources: int, fit: float | None, obsc: float | None,
                    fresh: float, fb: float, cfg: ArtistDiscoverySettings) -> tuple[float, dict[str, dict]]:
    """Blend the signals. Tag fit and obscurity are centred on 0.5 so an unknown or
    average artist is neither helped nor hurt; everything is shown in the breakdown."""
    parts: dict[str, dict] = {
        "similarity": {"value": round(base, 3), "weight": cfg.weight_similarity,
                       "points": base * cfg.weight_similarity},
        "agreement": {"value": n_sources, "weight": cfg.weight_agreement,
                      "points": cfg.weight_agreement * max(n_sources - 1, 0)},
        "tag_fit": {"value": None if fit is None else round(fit, 3), "weight": cfg.weight_tag_fit,
                    "points": 0.0 if fit is None else cfg.weight_tag_fit * (fit - 0.5)},
        "obscurity": {"value": None if obsc is None else round(obsc, 3), "weight": cfg.weight_obscurity,
                      "points": 0.0 if obsc is None else cfg.weight_obscurity * (obsc - 0.5)},
        "freshness": {"value": round(fresh, 3), "weight": cfg.weight_freshness,
                      "points": cfg.weight_freshness * fresh},
        "feedback": {"value": round(fb, 3), "weight": cfg.weight_feedback, "points": cfg.weight_feedback * fb},
    }
    total = sum(p["points"] for p in parts.values())
    for p in parts.values():
        p["points"] = round(p["points"], 3)
    return max(total, 0.0), parts

def assign_bucket(fit: float | None, cfg: ArtistDiscoverySettings) -> str:
    if fit is None:
        return "branching"  # no tag data: neither safe nor a stretch
    if fit >= cfg.close_fit:
        return "close"
    if fit < cfg.wildcard_fit:
        return "wildcard"
    return "branching"

def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0

def diversify(items: list[dict], strength: float, max_per_seed: int) -> list[dict]:
    """Greedy maximal-marginal-relevance order. Each item: {score, seeds, tags, ...}.
    Items that would exceed `max_per_seed` for their lead seed are deferred, not dropped."""
    pool = sorted(items, key=lambda x: -x["score"])
    if not pool:
        return []
    top = max(pool[0]["score"], 1e-9)
    picked: list[dict] = []
    deferred: list[dict] = []
    lead_counts: dict[str, int] = {}
    while pool:
        best_i, best_v = 0, None
        for i, it in enumerate(pool):
            sim = 0.0
            sset, tset = set(it.get("seeds", [])[:3]), set(it.get("tags", [])[:5])
            for p in picked[-12:]:
                sim = max(sim, 0.6 * _jaccard(sset, set(p.get("seeds", [])[:3])) +
                          0.4 * _jaccard(tset, set(p.get("tags", [])[:5])))
            v = it["score"] / top - strength * sim
            if best_v is None or v > best_v:
                best_i, best_v = i, v
        it = pool.pop(best_i)
        lead = (it.get("seeds") or [""])[0]
        if max_per_seed > 0 and lead and lead_counts.get(lead, 0) >= max_per_seed:
            deferred.append(it)
            continue
        lead_counts[lead] = lead_counts.get(lead, 0) + 1
        picked.append(it)
    return picked + deferred

def build_reason(seeds: list[str], shared: list[str], bucket: str, sources: list[str],
                 release: dict | None = None) -> str:
    """The always-available, data-only "why" line shown on every card."""
    if seeds:
        lead = seeds[0]
        n = len(seeds)
        s = (f"Linked to {n} of your top artists, mostly {lead}" if n > 1 else f"Similar to {lead}")
    else:
        s = "Suggested from your listening"
    if shared:
        s += f". Shares {', '.join(shared)}"
    extra = [x for x in sources if x != "lastfm"]
    if extra:
        s += f". Also suggested by {', '.join(extra)}"
    if release and release.get("title") and release.get("date"):
        s += f". New: {release['title']} ({release['date'][:4]})"
    return s + "."


# llm_assist.py

_EVIDENCE_NORM_RE = re.compile(r"[^a-z0-9]+")

def _evidence_norm(text: str) -> str:
    """Case/punctuation/separator/diacritic-blind word form: 'Beyoncé & JAY-Z' →
    'beyonce and jay z'. Diacritics are folded (not dropped) so accented names
    still line up with their ASCII scene-name spellings."""
    text = (text or "").replace("&", " and ")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return _EVIDENCE_NORM_RE.sub(" ", text.lower()).strip()

def _strip_release_group(release: str) -> str:
    """Scene names are 'Artist-Album-Tags-Year-GROUP': with 3+ hyphen-separated
    segments the last one is the uploader tag — drop it so a group name like
    PERFECT or OBZEN can never satisfy an album/artist check. Two-segment names
    ('Artist-Album') are left alone: there the tail IS the album."""
    segments = (release or "").split("-")
    if len(segments) >= 3:
        return "-".join(segments[:-1])
    return release or ""

def music_title_checks(release: str, candidate: str) -> Optional[dict[str, str]]:
    """Graded artist/album containment for music matches (v0.36.0, graded v0.37.0).

    Returns {"artist": grade, "album": grade} with grade in "strict" (whole-word
    match), "loose" (only separator-collapsed match — 'AC DC' in 'ACDC'), or "no";
    None when the candidate isn't 'Artist - Album'-shaped. Comparison is
    case/punctuation/diacritic-blind; the trailing release-group segment is
    stripped first; the first artist occurrence is removed before the album check
    so self-titled albums need a second occurrence. Strict grades are safe to
    build confidence ON; only a full "no" is safe to build doubt on — "loose"
    exists so near-miss spellings never count as contradictions."""
    candidate = candidate or ""
    if " - " not in candidate:
        return None
    artist, album = candidate.split(" - ", 1)
    rel = _evidence_norm(_strip_release_group(release))
    art = _evidence_norm(artist)
    alb = _evidence_norm(album)
    if not rel or not art or not alb:
        return None

    def grade(needle: str, hay: str) -> str:
        if f" {needle} " in f" {hay} ":
            return "strict"
        if needle.replace(" ", "") in hay.replace(" ", ""):
            return "loose"
        return "no"

    artist_grade = grade(art, rel)
    # Album is checked in the remainder after the first (whole-word) artist
    # occurrence, so a self-titled album needs its own second occurrence. A
    # loose-only artist match can't be cleanly excised — the album then checks
    # against the full name (rare: self-titled + collapsed spelling).
    if f" {art} " in f" {rel} ":
        remainder = f" {rel} ".replace(f" {art} ", " ", 1).strip()
    else:
        remainder = rel
    return {"artist": artist_grade, "album": grade(alb, remainder)}


# import_matcher.py

STUCK_STATES = {"importPending", "importFailed", "importBlocked"}

_SEASON_EP_RE = re.compile(r"[sS](\d{1,2})[eE](\d{1,3})")

_SEASON_RANGE_RE = re.compile(r"\b[sS](\d{1,2})\s*-\s*[sS]?(\d{1,2})\b")

_SEASON_ONLY_RE = re.compile(r"\b(?:[sS]|[sS]eason[ ._-])(\d{1,2})\b")

_ABSOLUTE_RANGE_RE = re.compile(r"\b(\d{2,4})\s*-\s*(\d{2,4})\b")

_PLACEHOLDER_EP_TITLE_RE = re.compile(
    r"^\s*(?:"
    r"tba|tbd|tbc"
    r"|to\s*be\s*(?:announced|determined|confirmed)"
    r"|unknown|untitled|no\s*title"
    r"|(?:episode|ep|chapter|part)\s*#?\s*\d+"
    r"|s\d{1,2}\s*e\d{1,3}"
    r")\s*[.!]?\s*$",
    re.IGNORECASE,
)

_RELEASE_DATE_RE = re.compile(r"(?<!\d)(19|20)(\d{2})[._\-\s]?(\d{2})[._\-\s]?(\d{2})(?!\d)")

_COMPLETE_RE = re.compile(r"\b(complete|collection|full[ ._-]?series)\b", re.IGNORECASE)

_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")

_JUNK_RE = re.compile(
    r"\b(2160p|1080p|720p|480p|576p|4k|uhd|x264|x265|h264|h265|hevc|avc|av1|"
    r"web[- ]?dl|webrip|bluray|blu[- ]?ray|bdrip|brrip|remux|hdtv|dvdrip|hdrip|"
    r"proper|repack|real|amzn|dsnp|nf|atvp|hulu|hmax|pmtv|itunes|"
    r"flac|alac|ape|wav|mp3|320|v0|v2|aac|dts|ac3|eac3|ddp?5\.?1|truehd|atmos|"
    r"dv|hdr(10)?(\+)?|dolby|vision|10bit|8bit|multi|dual|vostfr|internal|"
    r"sample|nfo|readnfo)\b", re.IGNORECASE)

_ED = r"[_\s.-]+"  # edition-phrase separator

_EDITION_JUNK_RE = re.compile(
    rf"\b(deluxe({_ED}edition)?|expanded({_ED}edition)?|limited({_ED}edition)?|"
    rf"special({_ED}edition)?|collector'?s?({_ED}edition)?|anniversary({_ED}edition)?|"
    rf"remaster(ed)?|remix|bonus|explicit|clean|instrumental|"
    rf"2cd|2disc|disc{_ED}?\d+|cd{_ED}?\d+|cd|dvd|bluray|vinyl|lp|ep|single|"
    rf"box{_ED}?set|digipak|japan(ese)?|eu|uk|us|fn|fathead)\b",
    re.IGNORECASE,
)

_DOWNGRADE_RE = re.compile(
    r"not an upgrade|album already imported|movie already imported|"
    r"episode file already imported|already exists on disk",
    re.IGNORECASE,
)

_QUALITY_GROUP_TAIL_RE = re.compile(
    r"(?i)\b(?:2160p|1080p|720p|480p|576p|4k|uhd|web-?dl|webrip|bluray|blu-?ray|"
    r"bdrip|brrip|remux|hdtv|dvdrip|x264|x265|h264|h265|hevc|av1)"
    r"[-.][A-Za-z][\w.-]{1,30}$"
)

def strip_release_junk(title: str, *, music: bool = False) -> str:
    """Deterministic release-name cleaner (v0.31.0+): quality/source/codec tags plus
    common uploader/release-group wrappers. Used before title similarity so groups
    like MeGusta / SubsPlease don't dilute the match.

    Conservative on trailing groups: only strip a hyphen/dot suffix when it follows
    a known quality token (e.g. ``1080p-MeGusta``), never a bare title word — that
    would eat episode titles like ``The.Winds.of.Winter``.

    ``music=True`` (Lidarr/Readarr) also strips edition/media-format tags
    (DELUXE, CD, 2CD, remaster, vinyl, …) that are not album-identity signals.
    """
    t = title or ""
    # Bracket tags: [SubsPlease], [A1B2C3D4], [1080p]
    t = re.sub(r"\[[^\]]{0,40}\]", " ", t)
    # Trailing parenthetical only when it looks like a hash/group, not a year
    t = re.sub(r"\((?!(?:19|20)\d{2}\))[^)]{0,40}\)$", " ", t)
    # Trailing -Group / .Group only after a quality/source token (replace the
    # whole match with just the quality token — drop the group suffix).
    t = _QUALITY_GROUP_TAIL_RE.sub(
        lambda m: re.split(r"[-.]", m.group(0))[0], t)
    t = _JUNK_RE.sub(" ", t)
    if music:
        t = _EDITION_JUNK_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()

def apply_custom_junk_rules(title: str, rules: list[dict] | None) -> tuple[str, list[str]]:
    """LLM-09 — user-authored, versioned regex strip rules, applied to the raw
    release title before the built-in strip_release_junk() and any
    heuristic/LLM matching sees it. Each rule: {"name", "pattern", "enabled"}.

    Fail-soft per rule: user-authored patterns are less trusted than the
    built-in regexes above, so an individual bad pattern is skipped (logged)
    rather than aborting the whole match — patterns are already validated at
    settings-save time, but a rule saved under an older, looser validation (or
    edited directly in the DB) must not be able to crash matching.

    Returns (cleaned_title, [names of rules that actually changed the text]) —
    the applied-names list is folded into the deterministic match rationale so
    which rule fired on which release is auditable, not a silent transform.
    """
    if not rules or not title:
        return title, []
    t = title
    applied: list[str] = []
    for rule in rules:
        if not rule.get("enabled", True):
            continue
        pattern = (rule.get("pattern") or "").strip()
        if not pattern:
            continue
        name = rule.get("name") or pattern
        try:
            new_t = re.sub(pattern, " ", t)
        except re.error as e:
            logger.warning(f"Junk strip rule '{name}' has invalid regex, skipped: {e}")
            continue
        if new_t != t:
            applied.append(name)
        t = new_t
    return re.sub(r"\s+", " ", t).strip(), applied

def _normalize(title: str, *, is_release: bool = False, music: bool = False) -> str:
    t = title or ""
    if is_release:
        t = strip_release_junk(t, music=music)
    t = t.lower()
    t = re.sub(r"[._\-\[\]()+]", " ", t)
    # *arr library titles keep punctuation (commas, colons, apostrophes) that release
    # filenames never carry — left unstripped this breaks the substring-containment
    # bonus below on otherwise-exact title matches (e.g. "Life, Larry..." vs "Life
    # Larry..." from a dot-separated filename).
    t = re.sub(r"[,;:'’!?]", "", t)
    t = _JUNK_RE.sub(" ", t)
    if music and is_release:
        t = _EDITION_JUNK_RE.sub(" ", t)
    t = _SEASON_EP_RE.sub(" ", t)
    t = _YEAR_RE.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()

def title_similarity(release_title: str, library_title: str, *,
                     source_app: str | None = None) -> float:
    music = source_app in ("lidarr", "readarr")
    a, b = _normalize(release_title, is_release=True, music=music), _normalize(library_title)
    if not a or not b:
        return 0.0
    ratio = SequenceMatcher(None, a, b).ratio()
    # Substring bonus: library title fully contained in the release name is a strong signal
    if b in a or a in b:
        ratio = max(ratio, 0.85)
    return min(1.0, ratio)

def extract_release_year(title: str) -> int | None:
    """First plausible 19xx/20xx year token in a release name, or None."""
    m = _YEAR_RE.search(title or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except (TypeError, ValueError):
        return None

def candidate_year(lib_item: dict | None, title: str | None = None) -> int | None:
    """Year from a Sonarr/Radarr library row, falling back to a (YYYY) title suffix."""
    if lib_item:
        y = lib_item.get("year")
        if isinstance(y, int) and 1900 <= y <= 2100:
            return y
        if isinstance(y, str) and y.isdigit():
            yi = int(y)
            if 1900 <= yi <= 2100:
                return yi
    m = re.search(r"\(((?:19|20)\d{2})\)\s*$", title or "")
    if m:
        return int(m.group(1))
    return None

def _parse_release_numbers(title: str) -> dict:
    """Best-effort numeric extraction from a release name.
    Returns {"season", "episode", "absolute", "pack_seasons", "complete", "absolute_range"}.
    The absolute candidate is the last standalone 2-4 digit number once S/E markers,
    years and quality junk are stripped — the common anime style ("Show - 1047 [Group]").
    A release with a season marker but no episode (S03, Season 3, S01-S03) or a
    complete-series marker is a pack: pack_seasons holds the covered seasons
    (None + complete=True = whole show). absolute_range (FI-08) is an anime
    batch-pack range like "001-100" with no S/E marker at all — only set when
    no season pattern matched."""
    t = title or ""
    season = episode = None
    pack_seasons = None
    complete = bool(_COMPLETE_RE.search(t))
    m = _SEASON_EP_RE.search(t)
    if m:
        season, episode = int(m.group(1)), int(m.group(2))
    else:
        mr = _SEASON_RANGE_RE.search(t)
        if mr:
            lo, hi = sorted((int(mr.group(1)), int(mr.group(2))))
            if hi - lo <= 50:
                pack_seasons = set(range(lo, hi + 1))
        else:
            ms = _SEASON_ONLY_RE.search(t)
            if ms:
                pack_seasons = {int(ms.group(1))}
    # FI-08 — absolute episode-number pack range (anime batch releases with no
    # S/E marker at all, e.g. "001-100"). Only tried once every season-based
    # pattern above has failed, so it can never misfire on a normal S/E or
    # season-pack title. Guards against a year range ("2011-2015") and against
    # implausible spans (a >2000-episode "pack" is almost certainly two
    # unrelated numbers, not a real absolute range).
    absolute_range = None
    if season is None and pack_seasons is None and not complete:
        ar = _ABSOLUTE_RANGE_RE.search(t)
        if ar:
            lo, hi = sorted((int(ar.group(1)), int(ar.group(2))))
            is_year_pair = 1900 <= lo <= 2100 and 1900 <= hi <= 2100
            if not is_year_pair and hi > lo and (hi - lo) <= 2000:
                absolute_range = (lo, hi)
    # FI-11 — strip a daily-series air date before any number is read out of the
    # name. "Show.2026.08.24" was otherwise yielding absolute=24 (the day of the
    # month) and, via the dashed form, an absolute_range of (8, 24) — numbers
    # that look like episode data but are just the date.
    if parse_release_date(t) is not None:
        t = _RELEASE_DATE_RE.sub(" ", t)
        absolute_range = None
    cleaned = re.sub(r"[._\-\[\]()+]", " ", t)
    cleaned = _SEASON_EP_RE.sub(" ", cleaned)
    cleaned = _JUNK_RE.sub(" ", cleaned)
    cleaned = _YEAR_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\b[eE][pP]?(?=\d)", " ", cleaned)  # "E1047" / "Ep47" → bare number
    nums = re.findall(r"\b(\d{2,4})\b", cleaned)
    absolute = int(nums[-1]) if nums else None
    return {"season": season, "episode": episode, "absolute": absolute,
            "pack_seasons": pack_seasons, "complete": complete, "absolute_range": absolute_range}

def _se_label(season, episode) -> str:
    s = f"S{season:02d}" if season is not None else "S??"
    e = f"E{episode:02d}" if episode is not None else "E??"
    return s + e

def queue_looks_like_quality_covered(message: str | None) -> bool:
    """True when the *arr queue statusMessages already establish that every
    track/episode is blocked as equal-or-better / already imported.

    Used as a Lidarr fallback when manualimport returns empty (filter/gone)
    or only unrelated rejections, but the queue itself says
    \"Not an upgrade for existing album file(s)\" / \"Album already imported\".
    Requires at least one upgrade/already-imported phrase and no signal that
    the failure is a match/parse problem instead."""
    if not message:
        return False
    m = message.lower()
    if not _DOWNGRADE_RE.search(m):
        return False
    # Don't treat match failures as quality-covered just because a sibling
    # phrase appears somewhere in a long multi-file message blob.
    blockers = (
        "couldn't find similar album",
        "unable to parse",
        "found multiple artists",
        "no files found are eligible",
    )
    if any(b in m for b in blockers):
        return False
    return True

def is_placeholder_episode_title(title: str | None) -> bool:
    """True when an *arr episode title carries no information to match against.

    Either genuinely absent, or one of the literal placeholders the metadata
    source writes while a title is still unpublished (FI-11). Both mean the
    same thing for scoring: there is nothing to compare, which is different
    from having compared and found a mismatch.
    """
    t = (title or "").strip()
    if not t:
        return True
    return bool(_PLACEHOLDER_EP_TITLE_RE.match(t))

def parse_release_date(title: str | None) -> date | None:
    """Air date embedded in a daily-series release name, if any.

    Returns the first token that forms a real calendar date, so an impossible
    pair (a "2020.2021" season range, a resolution) is skipped rather than
    accepted.
    """
    for m in _RELEASE_DATE_RE.finditer(title or ""):
        try:
            return date(int(m.group(1) + m.group(2)), int(m.group(3)), int(m.group(4)))
        except ValueError:
            continue  # e.g. month 20 — not a date, keep looking
    return None

def _episode_air_date(episode: dict) -> tuple[date | None, bool]:
    """(air date, came_from_utc) for an *arr episode.

    `airDate` is the series' own local air date, which is what scene release
    names are built from, so it is preferred. `airDateUtc` is the same instant
    in UTC and can land on the following day for a late-night show — the flag
    lets the caller allow a one-day tolerance in that case only.
    """
    raw = episode.get("airDate")
    if raw:
        try:
            return date.fromisoformat(str(raw)[:10]), False
        except ValueError:
            pass
    raw = episode.get("airDateUtc")
    if raw:
        try:
            return date.fromisoformat(str(raw)[:10]), True
        except ValueError:
            pass
    return None, False

def _airdate_score(rel_date: date | None, episode: dict) -> tuple[float | None, list[str]]:
    """Air-date corroboration — the daily-series equivalent of season/episode.

    For a daily show the air date *is* the episode's identity (it is what
    Sonarr itself matches on), and the release name carries a date where a
    season show would carry SxxEyy. None = nothing to compare.
    """
    if rel_date is None:
        return None, []
    ep_date, from_utc = _episode_air_date(episode)
    if ep_date is None:
        return None, []
    if ep_date == rel_date:
        return 1.0, [f"air date {rel_date.isoformat()} matched"]
    # Only when we had to fall back to the UTC timestamp: a show airing late
    # evening local time is already the next day in UTC, and the release is
    # named for the local date.
    if from_utc and abs((ep_date - rel_date).days) <= 1:
        return 1.0, [f"air date {rel_date.isoformat()} matched {ep_date.isoformat()} "
                     f"within a day (episode only carries a UTC timestamp)"]
    return 0.0, [f"air date mismatch ({rel_date.isoformat()} vs {ep_date.isoformat()})"]

def _numeric_se_score(parsed: dict, cand_season, cand_ep) -> tuple[float | None, list[str]]:
    """Standard season/episode comparison. None = nothing to compare (no corroboration)."""
    if parsed["episode"] is None or cand_ep is None:
        return None, ["no season/episode number parsed from release — title-only match"]
    if parsed["episode"] != cand_ep:
        return 0.0, [f"episode number mismatch ({_se_label(parsed['season'], parsed['episode'])} "
                     f"vs {_se_label(cand_season, cand_ep)})"]
    if parsed["season"] is not None and cand_season is not None and parsed["season"] != cand_season:
        # Hard penalty, not automatically disqualifying
        return 0.25, [f"episode number matched but season mismatch "
                      f"(S{parsed['season']:02d} vs S{cand_season:02d}) — hard penalty"]
    return 1.0, [f"season/episode {_se_label(cand_season, cand_ep)} matched"]

def score_pack_match(title_sim: float, target_seasons: set | None, complete: bool,
                     sibling_seasons: list[int], mapped_episodes: int | None,
                     total_episodes: int | None,
                     cfg: ImportMatchingSettings,
                     absolute_range: tuple[int, int] | None = None) -> tuple[float, bool, list[str], str]:
    """Pack-level score for a season/complete-series download (Sonarr).

    Numeric corroboration comes from the sibling queue records sharing the
    downloadId (season consistency) and, when available, file/episode coverage
    (manual-import preview vs the season's aired episode list). Full coverage
    earns full numeric credit and the rationale suggests an entire-season
    (or entire-series) import. Returns (score, has_numeric, parts, pack_label).

    absolute_range (FI-08, opt-in via cfg.anime_absolute_pack_coverage): an
    anime batch pack ("001-100") with no season marker — mapped/total_episodes
    are then absolute-number-scoped (see _pack_coverage), not season-scoped,
    so the label/suggestion/near-half caveat below are worded for that case
    instead of a season pack."""
    if absolute_range:
        lo, hi = absolute_range
        label = f"{lo}-{hi} (absolute)"
    elif target_seasons:
        lo, hi = min(target_seasons), max(target_seasons)
        label = f"S{lo:02d}" if lo == hi else f"S{lo:02d}-S{hi:02d}"
    else:
        label = "complete series"
    if absolute_range:
        suggestion = "full absolute-range import"
    else:
        suggestion = "entire-series import" if (complete and not target_seasons) else "entire-season import"
    parts = [f"absolute-numbered pack detected ({label})"] if absolute_range \
        else [f"season pack detected ({label})"]

    numeric: float | None = None
    if sibling_seasons and target_seasons and any(s not in target_seasons for s in sibling_seasons):
        outside = sorted({s for s in sibling_seasons if s not in target_seasons})
        numeric = 0.25
        parts.append(f"queue maps episodes outside {label} (season(s) "
                     f"{', '.join(str(s) for s in outside)}) — hard penalty")
    elif mapped_episodes is not None and total_episodes:
        ratio = mapped_episodes / total_episodes
        # FI-02: some shows (e.g. Hey Arnold-style segmented/anthology numbering)
        # have Sonarr aired-episode counts roughly double the actual downloadable
        # unit count, so a genuinely complete pack still reads as ~50% covered.
        # A numeric ratio can't safely tell that apart from a real half-downloaded
        # season (both land at the same ratio) without risking false full-confidence
        # on a truly partial pack, so this stays a rationale caveat, not a score
        # change — triage-only, matches the item's own "harmless today" scope.
        # FI-08: doesn't apply to an absolute_range pack — that's exactly the
        # case this feature already re-scopes the denominator to fix, so the
        # near-50% ambiguity this caveat warns about isn't present here.
        near_half = (not absolute_range) and mapped_episodes >= 2 and 0.4 <= ratio <= 0.6
        if ratio >= 0.9:
            numeric = 1.0
            parts.append(f"{mapped_episodes}/{total_episodes} episodes of {label} present in the "
                         f"download — {suggestion} suggested (accepting imports them all)")
        elif ratio >= 0.5:
            numeric = 0.75
            parts.append(f"partial pack coverage ({mapped_episodes}/{total_episodes} episodes of {label})")
        else:
            numeric = 0.5
            parts.append(f"sparse pack coverage ({mapped_episodes}/{total_episodes} episodes of {label})")
        if near_half:
            parts.append(f"coverage sits near 50% ({mapped_episodes}/{total_episodes}) — some shows "
                         f"double-count aired episodes (segmented/anthology numbering); this pack "
                         f"may actually be complete, verify manually before assuming it's partial")
    elif sibling_seasons:
        numeric = 0.75
        parts.append(f"{len(sibling_seasons)} queue record(s) map into {label} (full coverage unverified)")
    else:
        parts.append("no queue/episode data to corroborate the pack — title-only match")

    if numeric is None:
        return round(title_sim, 3), False, parts, label
    total_w = cfg.title_weight + cfg.number_weight
    score = (cfg.title_weight * title_sim + cfg.number_weight * numeric) / (total_w or 1.0)
    return round(score, 3), True, parts, label

def score_episode_match(raw_title: str, episode: dict, series_type: str,
                        cfg: ImportMatchingSettings) -> tuple[float, bool, list[str]]:
    """Episode-level multi-variable score for a Sonarr queue record.

    Independently evaluates episode-title similarity (heaviest factor, non-overriding)
    and numeric corroboration — S/E for standard series, absoluteEpisodeNumber for
    anime (with fallback to S/E when the absolute mapping is unpopulated, and a
    sanity guard against stale Sonarr absolute numbers). Returns
    (score 0-1, has_numeric_corroboration, human-readable per-variable parts)."""
    parts: list[str] = []
    parsed = _parse_release_numbers(raw_title)
    # Date digits are already excluded from `parsed` by _parse_release_numbers;
    # this is the same date read back for air-date corroboration below.
    rel_date = parse_release_date(raw_title)

    # FI-11 — an unpublished title is missing information, not contrary
    # information, so it leaves the weighted average entirely instead of
    # entering it as a zero. title_sim is None for "nothing to compare".
    ep_title = episode.get("title") or ""
    if is_placeholder_episode_title(ep_title):
        title_sim = None
        parts.append(
            (f"episode title “{ep_title}” is a placeholder" if ep_title
             else "episode has no title in the *arr yet")
            + " — excluded from scoring, matching on the remaining metadata")
    else:
        title_sim = title_similarity(raw_title, ep_title)
        parts.append(f"episode title similarity {round(title_sim * 100)}% vs “{ep_title}”")

    cand_season = episode.get("seasonNumber")
    cand_ep = episode.get("episodeNumber")
    cand_abs = episode.get("absoluteEpisodeNumber")
    is_anime = series_type == "anime" and cfg.anime_absolute_numbering

    numeric: float | None = None
    numeric_parts: list[str] = []
    if is_anime and cand_abs is not None and parsed["absolute"] is not None:
        # Guard: Sonarr absolute numbers can be stale for long-running anime —
        # past season 1 a true absolute number should exceed the relative episode number.
        implausible = (cand_season or 0) > 1 and cand_ep is not None and cand_abs <= cand_ep
        if parsed["absolute"] == cand_abs:
            if implausible:
                numeric = 0.5
                numeric_parts.append(
                    f"absolute episode #{cand_abs} matched but looks implausible "
                    f"(≤ episode {cand_ep} past season 1 — possibly stale Sonarr data) — down-weighted")
            else:
                numeric = 1.0
                numeric_parts.append(f"absolute episode #{cand_abs} matched (anime numbering)")
                if parsed["season"] is not None and cand_season is not None and parsed["season"] != cand_season:
                    numeric_parts.append(
                        f"season/episode mismatch ({_se_label(parsed['season'], parsed['episode'])} vs "
                        f"{_se_label(cand_season, cand_ep)}) explained by anime absolute numbering")
        else:
            # Absolute contradicts — an S/E match can still rescue it
            se_score, se_parts = _numeric_se_score(parsed, cand_season, cand_ep)
            if se_score == 1.0:
                numeric = 1.0
                numeric_parts.append(
                    f"absolute number mismatch (#{parsed['absolute']} vs #{cand_abs}) but " + se_parts[0])
            else:
                numeric = 0.0
                numeric_parts.append(f"absolute episode number mismatch (#{parsed['absolute']} vs #{cand_abs})")
    elif is_anime and cand_abs is None:
        # Absence of an absolute mapping ≠ mismatch — Sonarr simply hasn't populated it
        numeric, numeric_parts = _numeric_se_score(parsed, cand_season, cand_ep)
        if numeric is not None:
            numeric_parts.append("no absolute-number mapping in Sonarr — fell back to season/episode")
    else:
        se_score, se_parts = _numeric_se_score(parsed, cand_season, cand_ep)
        air_score, air_parts = _airdate_score(rel_date, episode)
        # FI-11 — for a daily series the air date is the episode's identity and
        # the filename has no SxxEyy to read, so it outranks whatever the S/E
        # leg made of the release name. For everything else it is a fallback
        # used only when no episode number could be parsed at all.
        if air_score is not None and (series_type == "daily" or se_score is None):
            numeric, numeric_parts = air_score, air_parts
        else:
            numeric, numeric_parts = se_score, se_parts

    parts.extend(numeric_parts)
    if numeric is None:
        if title_sim is None:
            # No title to compare and nothing corroborating it — this is the one
            # case where excluding the title must not be mistaken for a match.
            parts.append("no usable episode title and no numeric corroboration — cannot match")
            return 0.0, False, parts
        return round(title_sim, 3), False, parts
    if title_sim is None:
        # Title excluded: the numeric signal carries the score by itself rather
        # than being averaged against a zero it did nothing to earn.
        return round(numeric, 3), True, parts
    total = cfg.title_weight + cfg.number_weight
    score = (cfg.title_weight * title_sim + cfg.number_weight * numeric) / (total or 1.0)
    return round(score, 3), True, parts

def _is_stuck(rec: dict, include_stalled: bool = False) -> bool:
    if rec.get("trackedDownloadState") in STUCK_STATES:
        return True
    if rec.get("status") == "completed" and rec.get("trackedDownloadStatus") == "warning":
        return True
    if include_stalled and "stalled" in (rec.get("errorMessage") or "").lower():
        return True
    return False

def _within_grace(rec: dict, grace_minutes: int) -> bool:
    """True if the queue item is younger than the grace period (skip it — *arr may self-retry)."""
    if grace_minutes <= 0:
        return False
    added = rec.get("added")
    if not added:
        return False
    try:
        added_dt = datetime.fromisoformat(str(added).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return False
    return datetime.now(timezone.utc).replace(tzinfo=None) - added_dt < timedelta(minutes=grace_minutes)

def _queue_messages(rec: dict) -> str:
    msgs = []
    for sm in rec.get("statusMessages", []) or []:
        msgs.extend(sm.get("messages", []) or [])
        if sm.get("title"):
            msgs.append(sm["title"])
    if rec.get("errorMessage"):
        msgs.append(rec["errorMessage"])
    return "; ".join(msgs)[:1000]

def _album_display_title(item: dict) -> str:
    """'Artist - Album' for Lidarr album objects (artist may be nested or absent)."""
    album = (item.get("title") or "").strip()
    artist = ((item.get("artist") or {}).get("artistName")
              or item.get("artistName") or "").strip()
    if artist and album:
        return f"{artist} - {album}"
    return album or artist

def _book_display_title(item: dict) -> str:
    book = (item.get("title") or "").strip()
    author = ((item.get("author") or {}).get("authorName")
              or item.get("authorName") or "").strip()
    if author and book:
        return f"{author} - {book}"
    return book or author

MUSIC_CHECK_FLOOR = 0.88          # artist AND album whole-word confirmed in release

MUSIC_CHECK_CAP_WRONG_ALBUM = 0.45  # artist present, album absent → likely wrong album

MUSIC_CHECK_CAP_NO_ARTIST_LINKED = 0.55  # artist absent but album confirmed on an id-linked match

MUSIC_CHECK_CAP_JUNK = 0.35       # nothing of the candidate is in the release name

def _apply_music_checks(app_name: str, raw_title: str, matched_title: str,
                        confidence: float, parts: list[str], linked: bool) -> float:
    """Shape a Lidarr match's confidence with the deterministic containment checks
    (same evidence the LLM sees, applied without the LLM). `linked` = the match
    came from a downloadId/artistId link rather than global fuzzy similarity —
    linked matches with artist-less release names (common scene style for singles)
    are capped gently instead of treated as junk."""
    if app_name != "lidarr" or not matched_title:
        return confidence
    grades = music_title_checks(raw_title, matched_title)
    if not grades:
        return confidence
    artist, album = grades["artist"], grades["album"]
    if artist == "strict" and album == "strict":
        if confidence < MUSIC_CHECK_FLOOR:
            parts.append(f"release name contains both the candidate artist and album — "
                         f"confidence raised to {MUSIC_CHECK_FLOOR:.2f}")
            return MUSIC_CHECK_FLOOR
        parts.append("release name contains both the candidate artist and album")
        return confidence
    if artist == "no" and album == "strict" and linked:
        parts.append(f"candidate artist absent from release name (album title present, "
                     f"id-linked) — capped at {MUSIC_CHECK_CAP_NO_ARTIST_LINKED:.2f}")
        return min(confidence, MUSIC_CHECK_CAP_NO_ARTIST_LINKED)
    if artist == "no" and (album != "strict" or not linked):
        parts.append(f"candidate artist not found in release name — capped at "
                     f"{MUSIC_CHECK_CAP_JUNK:.2f}")
        return min(confidence, MUSIC_CHECK_CAP_JUNK)
    if album == "no":
        parts.append(f"candidate album not found in release name — capped at "
                     f"{MUSIC_CHECK_CAP_WRONG_ALBUM:.2f}")
        return min(confidence, MUSIC_CHECK_CAP_WRONG_ALBUM)
    parts.append("artist/album only loosely locatable in release name — confidence unchanged")
    return confidence

def _lidarr_readarr_match(app_name: str, rec: dict, history: list[dict],
                          library: list[dict],
                          junk_rules: list[dict] | None = None) -> tuple[int | None, str | None, float, list[str]]:
    """Album/book-aware identity match for Lidarr/Readarr (v0.34.0).

    Queue often has artistId/authorId but not albumId/bookId; history usually has
    both. Prefer history album/book → artist-scoped fuzzy album → global fuzzy.
    v0.37.0: Lidarr confidence is shaped by the deterministic containment checks
    (_apply_music_checks) on every match path.
    """
    raw_title = rec.get("title") or ""
    parts: list[str] = []
    raw_title, applied_rules = apply_custom_junk_rules(raw_title, junk_rules)
    if applied_rules:
        parts.append(f"junk rules applied: {', '.join(applied_rules)}")
    id_key = "albumId" if app_name == "lidarr" else "bookId"
    parent_key = "artistId" if app_name == "lidarr" else "authorId"
    display = _album_display_title if app_name == "lidarr" else _book_display_title
    lib_by_id = {item["id"]: item for item in library}

    download_id = rec.get("downloadId")
    hist = next((h for h in history if download_id and h.get("downloadId") == download_id), None)

    # 1. History album/book id — strongest for music/books
    if hist and hist.get(id_key) and hist[id_key] in lib_by_id:
        item = lib_by_id[hist[id_key]]
        title = display(item)
        sim = title_similarity(raw_title, title, source_app=app_name)
        # Also score against bare album/book title (release often omits artist prefix)
        sim = max(sim, title_similarity(raw_title, item.get("title") or "", source_app=app_name))
        parts.append(f"grab history links this downloadId to the library "
                     f"{'album' if app_name == 'lidarr' else 'book'} "
                     f"(title similarity {round(sim * 100)}%)")
        confidence = _apply_music_checks(app_name, raw_title, title,
                                         0.55 + 0.45 * sim, parts, linked=True)
        return hist[id_key], title, confidence, parts

    # 2. Queue/history parent id → fuzzy among that artist's/author's works
    parent_id = rec.get(parent_key) or (hist.get(parent_key) if hist else None)
    pool = library
    scoped = False
    if parent_id is not None:
        scoped_pool = [i for i in library
                       if i.get(parent_key) == parent_id
                       or (i.get("artist") or {}).get("id") == parent_id
                       or (i.get("author") or {}).get("id") == parent_id]
        if scoped_pool:
            pool = scoped_pool
            scoped = True

    best, best_score = None, 0.0
    for item in pool:
        s = max(
            title_similarity(raw_title, display(item), source_app=app_name),
            title_similarity(raw_title, item.get("title") or "", source_app=app_name),
        )
        if s > best_score:
            best, best_score = item, s
    if best and best_score > 0:
        title = display(best)
        if scoped:
            confidence = 0.55 + 0.45 * best_score
            parts.append(f"{app_name} queue maps artist/author; best "
                         f"{'album' if app_name == 'lidarr' else 'book'} match "
                         f"({round(best_score * 100)}% similarity)")
        else:
            confidence = 0.75 * best_score
            parts.append(f"fuzzy library {'album' if app_name == 'lidarr' else 'book'} "
                         f"match only ({round(best_score * 100)}% similarity)")
        confidence = _apply_music_checks(app_name, raw_title, title,
                                         confidence, parts, linked=scoped)
        return best["id"], title, confidence, parts

    return None, None, 0.0, parts


# auto_eligible.py

def passes_auto_thresholds(heuristic: float | None, llm: float | None,
                           cfg: ImportMatchingSettings) -> bool:
    """Dual-signal auto-import gate (v0.44.0). Pure, unit-tested.

    The algorithm leg compares the deterministic (heuristic) confidence against
    high_confidence_threshold; the LLM leg compares llm_confidence against
    llm_auto_threshold. auto_import_mode picks which leg(s) must pass. A missing
    LLM score fails the LLM leg (never treated as a pass)."""
    algo_ok = heuristic is not None and float(heuristic) >= cfg.high_confidence_threshold
    llm_ok = llm is not None and float(llm) >= cfg.llm_auto_threshold
    mode = (cfg.auto_import_mode or "either").lower()
    if mode == "algorithm":
        return algo_ok
    if mode == "llm":
        return llm_ok
    if mode == "both":
        return algo_ok and llm_ok
    return algo_ok or llm_ok  # "either" (default) — also any unknown value


# rules.py

MAX_RULES = 50

MAX_CONDITIONS = 12

GB = 1024 ** 3

NUM_OPS = ("gt", "gte", "lt", "lte", "eq", "ne")

STR_OPS = ("eq", "ne", "contains")

BOOL_OPS = ("eq",)

FIELDS: dict[str, tuple[str, str]] = {
    "media_type": ("str", "Type"),
    "library_section": ("str", "Library"),
    "title": ("str", "Title"),
    "parent_title": ("str", "Show / artist"),
    "size_gb": ("num", "Size (GB)"),
    "days_unwatched": ("num", "Days since last watched"),
    "days_in_library": ("num", "Days in library"),
    "watch_count": ("num", "Watch count"),
    "year": ("num", "Year"),
    "score": ("num", "Deletion score"),
    "protected": ("bool", "Protected"),
}

OPS_BY_KIND = {"num": NUM_OPS, "str": STR_OPS, "bool": BOOL_OPS}

class RuleError(ValueError):
    pass

def _clean_condition(c: Any) -> dict:
    if not isinstance(c, dict):
        raise RuleError("condition must be an object")
    field, op, value = c.get("field"), c.get("op"), c.get("value")
    if field not in FIELDS:
        raise RuleError(f"unknown field: {field!r}")
    kind = FIELDS[field][0]
    if op not in OPS_BY_KIND[kind]:
        raise RuleError(f"operator {op!r} not allowed for {field}")
    if kind == "num":
        try:
            value = float(value)
        except (TypeError, ValueError):
            raise RuleError(f"{field} needs a number")
    elif kind == "bool":
        if not isinstance(value, bool):
            raise RuleError(f"{field} needs true or false")
    else:
        value = str(value if value is not None else "").strip()
        if not value:
            raise RuleError(f"{field} needs a value")
        if len(value) > 200:
            raise RuleError(f"{field} value too long")
    return {"field": field, "op": op, "value": value}

def clean_rule(raw: Any, existing_ids: Optional[set] = None) -> dict:
    if not isinstance(raw, dict):
        raise RuleError("rule must be an object")
    name = str(raw.get("name") or "").strip()[:80]
    if not name:
        raise RuleError("rule needs a name")
    match = raw.get("match", "all")
    if match not in ("all", "any"):
        raise RuleError("match must be 'all' or 'any'")
    conds = raw.get("conditions")
    if not isinstance(conds, list) or not conds:
        raise RuleError("rule needs at least one condition")
    if len(conds) > MAX_CONDITIONS:
        raise RuleError(f"at most {MAX_CONDITIONS} conditions")
    rid = str(raw.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", rid):
        rid = f"r{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    return {"id": rid, "name": name, "match": match,
            "conditions": [_clean_condition(c) for c in conds]}


# upgrade_candidates.py

def _quality_name(file_obj: dict | None) -> str | None:
    q = ((file_obj or {}).get("quality") or {}).get("quality") or {}
    return q.get("name")

def parse_movies(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        f = r.get("movieFile") or {}
        out.append({
            "id": r.get("id"),
            "title": r.get("title") or "Unknown",
            "year": r.get("year"),
            "quality": _quality_name(f),
            "size": int(f.get("size") or 0),
            "monitored": bool(r.get("monitored", True)),
            "episodes": None,
        })
    return out

def parse_episodes(records: list[dict]) -> list[dict]:
    """Collapse episode rows to one row per series, so a 300-episode backlog is
    one line, not 300."""
    by: dict[Any, dict] = defaultdict(lambda: {"episodes": 0, "size": 0, "qualities": set()})
    titles: dict[Any, tuple] = {}
    for r in records:
        series = r.get("series") or {}
        sid = r.get("seriesId") or series.get("id")
        if sid is None:
            continue
        titles[sid] = (series.get("title") or "Unknown", series.get("year"),
                       bool(series.get("monitored", True)))
        agg = by[sid]
        agg["episodes"] += 1
        f = r.get("episodeFile") or {}
        agg["size"] += int(f.get("size") or 0)
        qn = _quality_name(f)
        if qn:
            agg["qualities"].add(qn)
    out = []
    for sid, agg in by.items():
        title, year, monitored = titles[sid]
        out.append({"id": sid, "title": title, "year": year,
                    "quality": ", ".join(sorted(agg["qualities"])) or None,
                    "size": agg["size"], "monitored": monitored,
                    "episodes": agg["episodes"]})
    return out


# playlist_generator.py

def _norm_artist(name: str) -> str:
    t = (name or "").lower().strip()
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()

def _normalize_genre_key(genre: str) -> str:
    """Canonical grouping key for a genre label (SP-14) — collapses case and
    punctuation/whitespace variants ("Hip-Hop" / "Hip Hop" / "hip_hop" all
    become "hip hop") so they never fragment into separate playlists."""
    t = (genre or "").strip().lower()
    t = re.sub(r"[-_/&]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()

def _resolve_genre_alias(genre: str, aliases: dict[str, str] | None) -> str:
    """Case-insensitive lookup in the user-curated genre_aliases map — resolves
    e.g. "Rap" → "Hip-Hop" when configured. Labels with no alias pass through
    unchanged."""
    if not aliases:
        return genre
    key = (genre or "").strip().lower()
    for alias, canonical in aliases.items():
        if (alias or "").strip().lower() == key:
            return canonical
    return genre

def merge_genre_groups(raw_by_genre: dict[str, list[dict]],
                       aliases: dict[str, str] | None = None) -> dict[str, list[dict]]:
    """Collapse near-duplicate genre labels into single buckets before playlist
    candidate generation (SP-14). Pure — no I/O, unit-tested directly.

    The display label for a merged group is whichever raw spelling
    contributed the most artists (ties broken by first-seen order, stable
    across runs for a given Qdrant scroll order)."""
    groups: dict[str, dict[str, Any]] = {}
    for raw_genre, artists in raw_by_genre.items():
        resolved = _resolve_genre_alias(raw_genre, aliases)
        key = _normalize_genre_key(resolved)
        bucket = groups.setdefault(key, {"artists": [], "counts": {}})
        bucket["artists"].extend(artists)
        bucket["counts"][resolved] = bucket["counts"].get(resolved, 0) + len(artists)

    out: dict[str, list[dict]] = {}
    for bucket in groups.values():
        label = max(bucket["counts"], key=lambda k: bucket["counts"][k])
        out[label] = bucket["artists"]
    return out

def _artists_for_template(by_genre: dict[str, list[dict]], genres: list[str],
                          aliases: dict[str, str] | None) -> list[dict]:
    """SP-12 — union of artists across a template's configured genre list,
    reusing the by_genre map _artists_by_genre already fetched (no extra
    Qdrant scroll). Dedupes by normalized artist name across genres."""
    target_keys = {_normalize_genre_key(_resolve_genre_alias(g, aliases)) for g in genres}
    seen: set[str] = set()
    out: list[dict] = []
    for g, artists in by_genre.items():
        if _normalize_genre_key(g) not in target_keys:
            continue
        for a in artists:
            key = _norm_artist(a["artist_name"])
            if key in seen:
                continue
            seen.add(key)
            out.append(a)
    return out


# services/import_matcher.py

def find_suspicious_files(candidates: list[dict], extensions: list[str]) -> list[str]:
    """Pure: filenames in a manual-import candidate list matching any of the given
    (case-insensitive) extensions. Unlike is_quality_downgrade, a single match is
    enough to flag the whole download — one malicious file hiding among otherwise
    legitimate ones is still a real risk. Returns the matched filenames (empty list
    = clean); extensions may be given with or without a leading dot."""
    exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions if e}
    if not exts:
        return []
    matches = []
    for f in candidates:
        path = f.get("path") or f.get("relativePath") or ""
        name = path.rsplit("/", 1)[-1]
        if not name:
            continue
        _, ext = os.path.splitext(name)
        if ext.lower() in exts:
            matches.append(name)
    return matches

def file_is_covered(candidate: dict) -> bool:
    """True when this manual-import candidate rejects as equal-or-better /
    already imported (not an upgrade). Pure, unit-tested."""
    reasons = [r.get("reason", "") for r in (candidate.get("rejections") or [])]
    return any(_DOWNGRADE_RE.search(r) for r in reasons)

def partition_import_candidates(candidates: list[dict]) -> tuple[list[dict], list[dict]]:
    """Split manual-import candidates into (importable, covered).

    Importable = not covered by equal-or-better / already-imported rejections.
    Covered files are skipped at accept time (v0.32.0 partial import).
    """
    importable, covered = [], []
    for f in candidates:
        if file_is_covered(f):
            covered.append(f)
        else:
            importable.append(f)
    return importable, covered


# integrations/sonarr.py

def build_sonarr_files(candidates: list[dict], series_id: int | None,
                              download_id: str, overrides: dict | None = None,
                              *, skip_covered: bool = True) -> list[dict]:
    """Map GET /manualimport candidates to ManualImport-command file entries
    (pure, unit-tested). Mirrors what Sonarr's own interactive import sends:
    flat seriesId + episodeIds, never the nested series/episodes objects.

    overrides: {raw_path: {"episode_id": int, ...}} — a user correction saved
    via the triage UI's editable Mapped To column. When a candidate's path has
    an override, its episodeIds are replaced with the corrected episode before
    building the command, so accept actually imports what the user picked.

    skip_covered (v0.32.0): omit files that reject as equal-or-better / already
    imported so gap-fill packs only push missing/upgrade episodes.
    """
    overrides = overrides or {}
    files = []
    for f in candidates:
        if skip_covered and file_is_covered(f):
            continue
        sid = (f.get("series") or {}).get("id") or f.get("seriesId") or series_id
        override = overrides.get(f.get("path"))
        episode_ids = [override["episode_id"]] if override else (
            f.get("episodeIds") or [e["id"] for e in (f.get("episodes") or []) if e.get("id")])
        if not sid or not episode_ids or not f.get("path"):
            continue
        entry = {
            "path": f["path"],
            "folderName": f.get("folderName"),
            "seriesId": sid,
            "episodeIds": episode_ids,
            "quality": f.get("quality"),
            "languages": f.get("languages") or [],
            "releaseGroup": f.get("releaseGroup"),
            "indexerFlags": f.get("indexerFlags") or 0,
            "releaseType": f.get("releaseType"),
            "downloadId": f.get("downloadId") or download_id,
        }
        files.append({k: v for k, v in entry.items() if v is not None})
    return files


# integrations/radarr.py

def build_radarr_files(candidates: list[dict], movie_id: int | None,
                              download_id: str, *, skip_covered: bool = True) -> list[dict]:
    """Map GET /manualimport candidates to ManualImport-command file entries
    (pure, unit-tested). Mirrors Radarr's interactive import: flat movieId,
    never the nested movie object.

    skip_covered (v0.32.0): omit equal-or-better / already-imported files.
    """
    files = []
    for f in candidates:
        if skip_covered and file_is_covered(f):
            continue
        mid = (f.get("movie") or {}).get("id") or f.get("movieId") or movie_id
        if not mid or not f.get("path"):
            continue
        entry = {
            "path": f["path"],
            "folderName": f.get("folderName"),
            "movieId": mid,
            "quality": f.get("quality"),
            "languages": f.get("languages") or [],
            "releaseGroup": f.get("releaseGroup"),
            "indexerFlags": f.get("indexerFlags") or 0,
            "downloadId": f.get("downloadId") or download_id,
        }
        files.append({k: v for k, v in entry.items() if v is not None})
    return files


# duplicate_finder.py
def _group_key(item) -> tuple:
    norm = _normalize(item.title)
    # Movies legitimately have same-title remakes ("The Thing" 1982 vs 2011) —
    # year disambiguates those. Shows/artists/albums rarely carry a dependable
    # per-item year in Plex's own metadata, and a genuine duplicate there is
    # virtually always the same title regardless of any year drift between
    # the two Plex entries, so year is deliberately not part of that key.
    year = item.year if item.media_type == "movie" else None
    return (item.media_type, norm, year)



MAX_HORIZON_DAYS = 3650


# storage_forecast.py
def project(current_bytes: int, net_per_day: float,
            capacity_bytes: Optional[int]) -> dict:
    """Pure projection from a net daily growth rate. Split out so the maths
    is testable without a database."""
    out = {"days_until_full": None, "full_date": None, "used_pct": None,
           "status": "no_capacity"}
    if not capacity_bytes or capacity_bytes <= 0:
        return out
    out["used_pct"] = round(current_bytes / capacity_bytes * 100, 1)
    if current_bytes >= capacity_bytes:
        out.update(days_until_full=0, full_date=_utcnow().date().isoformat(),
                   status="full")
    elif net_per_day <= 0:
        out["status"] = "shrinking" if net_per_day < 0 else "flat"
    else:
        days = (capacity_bytes - current_bytes) / net_per_day
        if days > MAX_HORIZON_DAYS:
            out["status"] = "distant"
        else:
            d = int(days)
            out.update(days_until_full=d, status="growing",
                       full_date=(_utcnow().date() + timedelta(days=d)).isoformat())
    return out



from dataclasses import dataclass


# root_cause.py
@dataclass
class RootCause:
    code: str
    label: str
    suggested_action: str


def classify_root_cause(item) -> RootCause:
    rationale = (item.match_rationale or "").lower()
    message = (item.message or "").lower()

    if item.status == "orphaned" or "no files" in message or "files are gone" in message:
        return RootCause(
            "missing_files", "Missing files",
            "Files are gone from the download client/disk — reject, or let auto-purge "
            "clear the stale queue entry.",
        )
    if "year mismatch" in rationale:
        return RootCause(
            "year_mismatch", "Year mismatch",
            "The release year doesn't match the library title's year — this is the "
            "wrong release (likely a different edition/remake). Reject.",
        )
    if item.quality_downgrade:
        return RootCause(
            "not_an_upgrade", "Not an upgrade",
            "Every file in this download scores below what's already in the library — "
            "reject, it will never import as-is.",
        )
    if item.suspicious_files:
        return RootCause(
            "suspicious_file", "Suspicious file type",
            "A file extension doesn't match a real media release — reject, and consider "
            "deleting it from the download client.",
        )
    if item.partial_import:
        return RootCause(
            "pack_partial", "Partial pack",
            "Some files are new/upgrades and some are already covered — use the "
            "gap-fill partial accept rather than a full reject.",
        )
    if "no library match found" in rationale:
        # A near-empty title after stripping known release-junk tokens (scene
        # groups, quality/codec tags, container extensions) usually means the
        # filename itself carried little real title signal to match against,
        # rather than a genuinely wrong/missing library entry.
        stripped = strip_release_junk(item.raw_title or "", music=item.source_app in ("lidarr", "readarr"))
        if len(stripped.strip()) < 4:
            return RootCause(
                "scene_name_junk", "Junk release name",
                "The release filename has almost no real title left after stripping "
                "scene tags/quality markers — verify by hand, this may not be worth "
                "matching at all.",
            )
        return RootCause(
            "no_match", "No library match",
            "No confident title match was found in the library — verify manually; "
            "this may be a wrong series/album or a title not yet in your library.",
        )
    if item.llm_agrees is False:
        return RootCause(
            "llm_disagrees", "LLM disagrees",
            "The LLM review flagged a mismatch with the suggested match — check its "
            "rationale before accepting.",
        )
    if "no numeric corroboration" in rationale:
        return RootCause(
            "weak_numeric_match", "Weak episode/track match",
            "The title matched but episode/track numbering didn't corroborate it — "
            "spot-check before accepting.",
        )
    if (item.confidence or 0) < 0.3:
        return RootCause(
            "low_confidence", "Low confidence",
            "Overall match confidence is low without one specific known cause — "
            "review manually.",
        )
    return RootCause(
        "unclassified", "Unclassified",
        "No specific root cause detected — review manually.",
    )


# youtube_filter.py
DEFAULT_BLOCKED_CHANNELS: list[str] = [
    "Funhaus", "astrogoblin", "BroughtYouThisThing", "PyroLIVE", "Inside Games",
    "Dr Insanity", "Explore With Us", "Nexpo", "RedLetterMedia", "OneyPlays",
    "Internet Today", "Mythical Kitchen", "Corridor Crew", "Signified B Sides",
]

# Platforms that indicate genuine musical distribution
MUSIC_LINK_TYPES: set[str] = {
    "spotify", "apple", "itunes", "itun", "deezer", "bandcamp",
    "tidal", "qobuz", "soundcloud", "discogs", "allmusic", "beatport",
    "genius", "rateyourmusic", "songkick", "bandsintown",
}

# Musical genre tokens that indicate musical artistry
MUSIC_GENRE_KEYWORDS: set[str] = {
    "rock", "metal", "pop", "indie", "electronic", "hip hop", "hip-hop",
    "rap", "punk", "jazz", "folk", "rnb", "r&b", "ambient", "classical",
    "blues", "soul", "shoegaze", "house", "techno", "dance", "synthpop",
    "reggae", "ska", "country", "alternative", "emo", "hardcore",
    "instrumental", "acoustic", "lo-fi", "lofi", "soundtrack", "post-rock",
    "screamo", "math rock", "post-hardcore", "electronic rock",
}

# Tags commonly assigned to non-music YouTube channels/creators/podcasts
NON_MUSIC_TAGS: set[str] = {
    "youtube", "youtuber", "youtubers", "podcast", "podcasts", "gaming",
    "lets play", "let's play", "streamer", "streamers", "twitch", "vlog",
    "vlogs", "vlogger", "vloggers", "video essay", "comedy group",
    "comedy troupe", "talk show", "actual play", "audiobook", "commentary",
}

# Phrases in bio or disambiguation that signify non-music channels
NON_MUSIC_PHRASES: list[str] = [
    "youtube channel",
    "youtuber",
    "content creator",
    "gaming channel",
    "video podcast",
    "twitch streamer",
    "let's play",
    "division of rooster teeth",
    "entertainment company",
    "comedy group",
    "comedy troupe",
    "commentary youtuber",
]


def normalize_channel_name(name: str) -> str:
    """Normalize names for case- and whitespace-insensitive matching."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def is_name_in_blocked_channels(name: str, blocked_channels: list[str] | None) -> bool:
    """Check if an artist name matches the configured blocked channels list."""
    if not name or not blocked_channels:
        return False
    norm_name = normalize_channel_name(name)
    if not norm_name:
        return False
    for b in blocked_channels:
        if normalize_channel_name(b) == norm_name:
            return True
    return False


def has_music_platform_links(links: list[dict] | list[str] | None) -> bool:
    """Check if links from Lidarr or MusicBrainz contain recognized music platforms."""
    if not links:
        return False
    for link in links:
        link_name = ""
        if isinstance(link, dict):
            link_name = (link.get("name") or "").lower()
            url = (link.get("url") or "").lower()
            if any(p in url for p in MUSIC_LINK_TYPES):
                return True
        elif isinstance(link, str):
            link_name = link.lower()
        if link_name in MUSIC_LINK_TYPES:
            return True
    return False


def has_music_genres(genres: list[str] | None) -> bool:
    """Check if tags or genres contain recognized musical categories."""
    if not genres:
        return False
    for g in genres:
        g_clean = (g or "").lower()
        if any(kw in g_clean for kw in MUSIC_GENRE_KEYWORDS):
            return True
        for token in re.split(r"[\s\-_/]+", g_clean):
            if token in MUSIC_GENRE_KEYWORDS:
                return True
    return False


def has_non_music_tags(genres: list[str] | None) -> bool:
    """Check if tags contain non-music YouTube/creator/podcast tags."""
    if not genres:
        return False
    for g in genres:
        g_clean = (g or "").lower()
        if g_clean in NON_MUSIC_TAGS:
            return True
        for token in re.split(r"[\s\-_/]+", g_clean):
            if token in NON_MUSIC_TAGS:
                return True
    return False


def bio_indicates_non_music(bio: str | None) -> bool:
    """Check if artist bio or disambiguation contains non-music channel phrases."""
    if not bio:
        return False
    bio_lower = bio.lower()
    return any(phrase in bio_lower for phrase in NON_MUSIC_PHRASES)


def is_non_music_channel(
    name: str,
    *,
    mbid: str | None = None,
    tags: list[str] | None = None,
    bio: str | None = None,
    lidarr_artist_data: dict[str, Any] | None = None,
    in_library: bool = False,
    blocked_channels: list[str] | None = None,
) -> tuple[bool, str]:
    """Classify whether an entity is a non-music YouTube channel/podcast/creator.

    Returns:
        (is_non_music: bool, reason: str)

    Crucial false-positive shield:
    - If in_library is True, NEVER flagged as non-music channel.
    - If artist has music streaming links (Spotify, Apple, Deezer, etc.) or verified
      music genres, they are protected from being classified as a non-music channel,
      even if they operate an active YouTube channel.
    """
    # Shield 1: If user already owns this artist in Lidarr or Plex, it is a music artist
    if in_library:
        return False, "owned_in_library"

    # Match 1: Explicit user-configured blocked channels list
    if is_name_in_blocked_channels(name, blocked_channels):
        return True, "matches_blocked_channels"

    # Extract signals from Lidarr artist lookup data if provided
    links = (lidarr_artist_data.get("links") if lidarr_artist_data else None) or []
    lidarr_genres = (lidarr_artist_data.get("genres") if lidarr_artist_data else None) or []
    all_tags = list(tags or []) + list(lidarr_genres)
    disambiguation = (lidarr_artist_data.get("disambiguation") if lidarr_artist_data else "") or ""

    music_links = has_music_platform_links(links)
    music_genres = has_music_genres(all_tags)
    non_music_tags = has_non_music_tags(all_tags)
    bio_non_music = bio_indicates_non_music(bio) or bio_indicates_non_music(disambiguation)

    # Shield 2: Strong music signals protect musicians who also have YouTube presence
    if music_links and music_genres:
        return False, "verified_musician_links_and_genres"
    if music_links and not non_music_tags and not bio_non_music:
        return False, "verified_musician_platform_presence"

    # Flag 1: Bio or disambiguation specifically states it is a YouTube channel / creator
    if bio_non_music and not music_genres and not music_links:
        return True, "bio_indicates_youtube_or_podcast"

    # Flag 2: Has non-music tags (youtube, podcast, gaming) and no music genres
    if non_music_tags and not music_genres:
        return True, "non_music_tags"

    # Flag 3: Ghost MusicBrainz entry (has MBID but 0 music links, 0 music genres,
    # and either 0 albums in Lidarr or explicit non-music signals like Funhaus)
    if lidarr_artist_data:
        albums = lidarr_artist_data.get("albums") or []
        discogs_id = lidarr_artist_data.get("discogsId") or 0
        tadb_id = lidarr_artist_data.get("tadbId") or 0
        has_any_albums = len(albums) > 0 or bool(lidarr_artist_data.get("lastAlbum"))
        if not music_links and not music_genres and not has_any_albums and discogs_id == 0 and tadb_id == 0:
            if bio_non_music or non_music_tags or is_name_in_blocked_channels(name, blocked_channels):
                return True, "ghost_entry_no_music_data"

    return False, "clean"


# llm_match_log.py
_GOOD_RESOLUTIONS = {"accepted", "auto_resolved"}
# "orphaned" is deliberately NOT in here — real finding from testing this
# against live data: the resolution reflects whether the download's files
# were still there when the row closed, not whether the LLM's match
# judgment was right. An orphaned row can happen after a perfectly correct
# agree — the download client removed the torrent for reasons that have
# nothing to do with match quality. Scoring it as "the LLM was wrong" would
# conflate two unrelated failure modes and produce a misleading accuracy
# number (an early version of this code did exactly that: 47 real logged
# calls, 100% agree rate, but only an 8.5% "outcome match" — because 43 of
# them were orphaned, not because the matches were bad).
_BAD_RESOLUTIONS = {"rejected"}


def _group_stats(rows: list[LlmMatchLog]) -> dict:
    """LLM-06 — aggregate one group of log rows into the numbers the accuracy
    dashboard shows. `outcome_agreement_rate` is the closest thing to a real
    accuracy signal this app has: of calls with BOTH a parsed verdict and a
    closed ground-truth resolution that actually reflects match quality
    (accepted/auto_resolved/rejected — NOT orphaned, see _BAD_RESOLUTIONS),
    how often did "agrees" line up with the row eventually being accepted/
    auto-resolved (agrees=True) or rejected (agrees=False)? It's a proxy, not ground truth on the LLM's
    reasoning — a right verdict for the wrong reason still counts as agreement
    here — but it's the only closed-loop signal available without a human
    labeling pass."""
    total = len(rows)
    if total == 0:
        return {
            "total": 0, "parse_ok_rate": None, "agree_rate": None,
            "enforced_rate": None, "avg_latency_ms": None,
            "outcome_agreement_rate": None, "outcome_sample_size": 0,
            "resolution_breakdown": {},
        }
    parsed = [r for r in rows if r.parse_ok]
    agreeing = [r for r in parsed if r.agrees is True]
    enforced = [r for r in parsed if r.enforced]
    latencies = [r.latency_ms for r in rows if r.latency_ms is not None]

    resolution_breakdown: dict[str, int] = {}
    for r in rows:
        if r.resolution:
            resolution_breakdown[r.resolution] = resolution_breakdown.get(r.resolution, 0) + 1

    scored = [r for r in parsed if r.agrees is not None and r.resolution in _GOOD_RESOLUTIONS | _BAD_RESOLUTIONS]
    correct = sum(1 for r in scored
                 if (r.agrees and r.resolution in _GOOD_RESOLUTIONS)
                 or (not r.agrees and r.resolution in _BAD_RESOLUTIONS))

    return {
        "total": total,
        "parse_ok_rate": round(len(parsed) / total, 3),
        "agree_rate": round(len(agreeing) / len(parsed), 3) if parsed else None,
        "enforced_rate": round(len(enforced) / len(parsed), 3) if parsed else None,
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "outcome_agreement_rate": round(correct / len(scored), 3) if scored else None,
        "outcome_sample_size": len(scored),
        "resolution_breakdown": resolution_breakdown,
    }


# playlist_generator.py SP-09 / SP-11 / SP-02. Local adapters supply all remote inputs.
def _norm_title(name: str) -> str:
    return " ".join((name or "").strip().lower().split())


def _is_blacklisted(artist_name: str, blocked: set[str]) -> bool:
    return bool(blocked) and _norm_artist(artist_name) in blocked


def related_seed(seed_artist, monitored, similar):
    result: list[dict] = []
    seed_key = _norm_artist(seed_artist)
    if seed_key in monitored:
        result.append(monitored[seed_key])
    for s in similar:
        name = (s.get("name") or "").strip() if isinstance(s, dict) else ""
        key = _norm_artist(name)
        if key and key != seed_key and key in monitored:
            result.append(monitored[key])
    return result


def sonic_bias(near, candidates):
    if not near:
        return candidates
    preferred = [t for t in candidates if t.plex_rating_key in near]
    rest = [t for t in candidates if t.plex_rating_key not in near]
    return preferred + rest
