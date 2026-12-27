"""Pure excerpts from Lidarr Cleaner. Source ranges and commit in sources.json. GPLv3."""
import re

DUPLICATE_ACTIONS = ("skip", "keep", "remove", "merge")

_SAFE_WORD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .&'()/+\-]{0,39}$")


def overlay_settings(config: dict) -> dict:
    """The beets settings this app passes (only the ones you set), as beets' nested config."""
    out = {}
    action = str(config.get("BEETS_DUPLICATE_ACTION") or "").strip().lower()
    if action in DUPLICATE_ACTIONS:
        out.setdefault("import", {})["duplicate_action"] = action
    try:
        pct = float(config.get("BEETS_MATCH_PERCENT") or 0)
    except (TypeError, ValueError):
        pct = 0
    if 50 <= pct <= 100:
        out.setdefault("match", {})["strong_rec_thresh"] = round((100 - pct) / 100, 4)

    def words(key):
        items = config.get(key) or []
        items = items if isinstance(items, list) else str(items).split(",")
        return [str(w).strip() for w in items if _SAFE_WORD.match(str(w).strip())]
    countries, media, ignored = words("BEETS_PREFER_COUNTRIES"), words("BEETS_PREFER_MEDIA"), words("BEETS_IGNORED_MEDIA")
    if countries:
        out.setdefault("match", {}).setdefault("preferred", {})["countries"] = countries
    if media:
        out.setdefault("match", {}).setdefault("preferred", {})["media"] = media
    if ignored:
        out.setdefault("match", {})["ignored_media"] = ignored
    return out
