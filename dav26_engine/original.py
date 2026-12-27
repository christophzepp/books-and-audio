"""Selected functions from the adapted /app CardAndCalSyncer sources (MIT).
Copyright (c) 2026 cutzenfriend. See LICENSE and ../DAV26.md.
"""
import re
import urllib.parse
from typing import Any

TOKEN_DIR = "/unused"  # Never read or write token files. OAuth lives in encrypted state.
ICLOUD_CAL_URL = "https://caldav.icloud.com/"
ICLOUD_CARD_URL = "https://contacts.icloud.com/"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPES = ("https://www.googleapis.com/auth/calendar "
                 "https://www.googleapis.com/auth/carddav")


# store.py
def storage_name(account_id: str, service: str) -> str:
    """Deterministic vdirsyncer storage name for (account, service)."""
    suf = "cal" if service == "calendar" else "card"
    return f"acc_{account_id}_{suf}"


# store.py
def vpair_name(pair_id: str, collection: str) -> str:
    """vdirsyncer pair name for a single CaCs mapping.

    Each mapping is synced as its own vdirsyncer pair so (a) per-mapping
    direction (read_only on a storage) doesn't have to be uniform across the
    pair, and (b) vdirsyncer's per-pair discovery cache key — which hashes the
    collections list + both storage configs incl. read_only — never collides
    between mappings of differing direction. Its status/cache live under this
    name, leaving the shared `<pid>.collections` register cache (used by
    clear/fix/enrich) untouched.
    """
    # vdirsyncer pair/storage names allow only [A-Za-z0-9_] (no hyphens etc.)
    safe = re.sub(r"[^A-Za-z0-9_]", "_", collection)
    return f"{pair_id}__{safe}"


# confgen.py
def mapping_dirconf(coll: list[Any], pair: dict[str, Any]) -> tuple[str, str]:
    """Per-mapping (direction, conflict_resolution).

    Direction/conflict live on the collection entry as elements [3]/[4];
    collections saved before per-mapping settings existed fall back to the
    pair-level values, then to the defaults.
    """
    direction = (coll[3] if len(coll) >= 4 and coll[3] else None) \
        or pair.get("direction", "both")
    if direction not in ("both", "a_to_b", "b_to_a"):
        direction = "both"
    conflict = (coll[4] if len(coll) >= 5 and coll[4] else None) \
        or pair.get("conflict_resolution", "a wins")
    return direction, conflict


# enrich.py
def _unfold(raw: str) -> str:
    return re.sub(r"\r?\n[ \t]", "", raw or "")


# enrich.py
def _field(text: str, name: str) -> str | None:
    m = re.search(rf"(?im)^{name}(?:;[^:\r\n]*)?:(.*)$", text)
    return m.group(1).strip() if m else None


# enrich.py
def _fmt_dt(v: str | None) -> str | None:
    if not v:
        return None
    m = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2}))?", v)
    if not m:
        return v
    y, mo, d, hh, mi = m.groups()
    s = f"{y}-{mo}-{d}"
    return f"{s} {hh}:{mi}" if hh else s


# enrich.py
def parse_item(raw: str) -> tuple[str | None, str | None]:
    """Return (title, subtitle) from an iCal/vCard payload."""
    text = _unfold(raw)
    if "BEGIN:VCARD" in text:
        return _field(text, "FN"), None
    title = _field(text, "SUMMARY")
    sub = _fmt_dt(_field(text, "DTSTART"))
    return title, sub


# enrich.py
def build_collection_config(account_id: str, acc: dict[str, Any], service: str,
                            delta: dict) -> dict[str, Any] | None:
    """Reconstruct the resolved per-collection storage config (base + cache delta),
    mirroring what vdirsyncer built at discover time. Works for DAV and Google.
    """
    is_cal = service == "calendar"
    kind = acc.get("kind", "caldav")
    if kind == "google":
        base = {
            "type": "google_calendar" if is_cal else "google_contacts",
            "token_file": f"{TOKEN_DIR}/{storage_name(account_id, service)}.token",
            "client_id": acc.get("client_id", "") or "",
            "client_secret": acc.get("client_secret", "") or "",
        }
    elif kind == "icloud":
        base = {"type": "caldav" if is_cal else "carddav",
                "url": ICLOUD_CAL_URL if is_cal else ICLOUD_CARD_URL,
                "username": acc.get("username", "") or "",
                "password": acc.get("password", "") or ""}
    else:  # generic caldav/carddav (Microsoft, Nextcloud, ...)
        base = {"type": "caldav" if is_cal else "carddav",
                "url": acc.get("cal_url" if is_cal else "card_url", "") or "",
                "username": acc.get("username", "") or "",
                "password": acc.get("password", "") or ""}
    full = {**base, **(delta or {})}
    # need at least a resolved url (DAV) or a collection (Google) to address it
    if not full.get("url") and not full.get("collection"):
        return None
    return full


# main.py
def _parse_oauth_response(pasted: str) -> tuple[str | None, str | None]:
    """Extract (code, state) from a pasted full redirect URL or query string."""
    pasted = (pasted or "").strip()
    query = urllib.parse.urlparse(pasted).query or pasted
    params = urllib.parse.parse_qs(query)
    return (params.get("code", [None])[0], params.get("state", [None])[0])
