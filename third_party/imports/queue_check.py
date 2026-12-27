"""Pure excerpts from Lidarr Cleaner. Source ranges and commit in sources.json. GPLv3."""
import datetime
import re

VIDEO_EXTENSIONS = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".webm", ".mpg", ".mpeg",
                    ".vob", ".flv", ".m2ts"}
ARCHIVE_PATTERN = re.compile(r"\.(rar|zip|7z|tar|gz|tgz|bz2|xz|r\d\d|\d{3})$", re.I)

def _parse_time(value):
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def days_in_queue(record: dict, now: datetime.datetime = None):
    """Days since Lidarr grabbed it ("added"), or None if Lidarr didn't say."""
    added = _parse_time(record.get("added"))
    if not added:
        return None
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if added.tzinfo is None:
        added = added.replace(tzinfo=datetime.timezone.utc)
    return max(0.0, (now - added).total_seconds() / 86400)
