"""Local excerpts. Provenance and modifications in IMPORTS24.md.

Lidarr Cleaner 0b93053a scheduler.py and notify.py (GPL-3.0).
Importarr f78ad402 agent.py (GPL-3.0). See third_party/importarr/LICENSE.
Lidarr AI Import 2a346464 ai/base.py, Decision only.
"""

import datetime
from dataclasses import dataclass

EVERY_HOURS = {"12h": 12, "6h": 6, "1h": 1}


def _at(config: dict) -> datetime.time:
    try:
        h, m = str(config.get("SCHEDULE_AT", "07:00")).split(":")[:2]
        return datetime.time(int(h) % 24, int(m) % 60)
    except (ValueError, TypeError):
        return datetime.time(7, 0)


def next_run(config: dict, now: datetime.datetime = None):
    """When the next scheduled run is due, or None when the schedule is off."""
    if not config.get("SCHEDULE_ENABLED"):
        return None
    now = (now or datetime.datetime.now()).replace(second=0, microsecond=0)
    every, at = str(config.get("SCHEDULE_EVERY", "day")).lower(), _at(config)
    start = now.replace(hour=at.hour, minute=at.minute)
    if every in EVERY_HOURS:
        step = datetime.timedelta(hours=EVERY_HOURS[every])
        candidate = start - datetime.timedelta(days=1)
        while candidate <= now:
            candidate += step
        return candidate
    candidate = start if start > now else start + datetime.timedelta(days=1)
    if every == "weekdays":
        while candidate.weekday() >= 5:
            candidate += datetime.timedelta(days=1)
    return candidate


def should_send(config: dict, summary: dict) -> bool:
    if not config.get("NOTIFICATIONS_ENABLED"):
        return False
    if str(config.get("NOTIFY_WHEN", "problems")).lower() == "always":
        return True
    return bool(
        summary.get("attention")
        or summary.get("failed")
        or summary.get("interrupted")
        or summary.get("lidarr_unreachable")
        or summary.get("programs")
    )


@dataclass
class Decision:
    action: str  # "apply" | "needs_review" | "skip"
    candidate_index: int | None
    confidence: float
    reasoning: str

    @classmethod
    def needs_review(cls, reasoning: str) -> "Decision":
        return cls(action="needs_review", candidate_index=None, confidence=0.0, reasoning=reasoning)


AUDIO_EXTS = (".flac", ".mp3", ".opus", ".ogg", ".m4a", ".wav", ".aac", ".wma")


def audio_folder_from_files(files: list[str]) -> str | None:
    """Importarr lidarr.py, folder identification only, never a filesystem operation."""
    for f in files:
        base = f.rsplit("/", 1)[-1]
        if base.lower().endswith(AUDIO_EXTS):
            return f.rsplit("/", 1)[0] if "/" in f else f
    return None


async def read_tool(lidarr, event, name, args):
    """Importarr _execute, only the explicitly bound metadata reads."""
    try:
        if name == "find_library_artists":
            return await lidarr.find_library_artists(args.get("name", ""))
        if name == "get_artist":
            return await lidarr.get_artist(args["artistId"])
        if name == "artist_albums":
            return await lidarr.artist_albums(args["artistId"])
        if name == "get_album":
            return await lidarr.get_album(args["albumId"])
        if name == "history":
            return await lidarr.history(download_id=event.downloadId or None)
        if name == "finish":
            return {"ok": True}
        return {"error": f"unknown tool {name}"}
    except (IndexError, KeyError, TypeError) as e:
        return {"error": str(e)}
