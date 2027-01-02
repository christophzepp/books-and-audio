"""Bounded Jellyfin evidence. Never open media files or use player credentials."""
import datetime as dt
import hashlib
from itertools import chain
import re
import subprocess
import threading
import time
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Berlin")
MAX = 16 * 1024 * 1024
HEADER = re.compile(rb"(?m)^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)? [+-]\d\d:\d\d)\] ")
LIMIT = re.compile(r"(?:currently busy|too many requests|rate[ -]limit(?:ed| exceeded)|"
                   r"\b(?:HTTP(?:/[0-9.]+)?(?: error)?|(?:response )?status(?: ?code)?)(?: is| was)?"
                   r"[: =]+(?:429|503)\b)", re.I)
PATH = re.compile(r'["\x27](/[^\n"\r?]+\.(?:mkv|m4[avb]|mov|mp[34]|avi|flac|ogg|opus|webm|wav|ts|m2ts|aac|wm[av]))["\x27]', re.I)
# Fixed executable, container and date-based log paths. No input from socket clients.
READ = '''if [ ! -f "$1" ]; then echo missing; exit; fi
set -e
set -- "$@" $(stat -c '%i %s' "$1")
start="$3"
if [ "$2" != "$5" ] || [ "$3" -gt "$6" ]; then start=0; fi
if [ "$(( $6 - start ))" -gt "$4" ]; then start=$(( $6 - $4 )); fi
echo "$5 $start $6"
if [ "$start" -lt "$6" ]; then tail -c "+$((start+1))" "$1" | head -c "$(( $6 - start ))"; fi'''


def read_day(day, cursor=(0, 0), limit=MAX):
    reply = subprocess.run(
        ["/usr/bin/docker", "exec", "jellyfin", "sh", "-c", READ, "sh",
         day.strftime("/config/log/log_%Y%m%d.log"), str(cursor[0]), str(cursor[1]), str(limit)],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=7).stdout
    head, _, data = reply.partition(b"\n")
    if head == b"missing":
        return None
    inode, start, end = map(int, head.split())
    if not 0 <= end - start == len(data) <= limit:
        raise ValueError("Unvollständiges Jellyfin-Protokoll")
    return inode, start, end, data


def events(data, now):
    previous = None
    for following in chain(HEADER.finditer(data), (None,)):
        if previous is not None:
            start = previous.end()
            stop = min(start + 8192, following.start() if following else len(data))
            block = data[start:stop]
            if block.startswith((b"[ERR]", b"[WRN]", b"[FTL]")):
                try:
                    at = int(dt.datetime.fromisoformat(previous[1].decode().replace(" +", "+").replace(" -", "-")).timestamp())
                except ValueError:
                    at = 0
                if now - 86400 < at <= now:
                    event = classify(block.decode("utf-8", "replace"))
                    if event:
                        yield previous.start(), (at, *event)
        previous = following


def classify(text):
    lower = text.lower()
    if "musicbrainz" in lower and LIMIT.search(text):
        return "busy", "", ""
    if any(x in lower for x in ("permission denied", "access denied", "sharing violation",
                                 "no such file", "file not found", "being used by another process")):
        return
    if "streams and format are both null" in lower:
        reason = "probe"
    elif "invalid data found when processing input" in lower:
        reason = "invalid"
    elif "moov atom not found" in lower or "file ended prematurely" in lower:
        reason = "truncated"
    else:
        return
    paths = set(PATH.findall(text))
    if len(paths) == 1:
        path = paths.pop()
        name = "".join(c for c in path.rsplit("/", 1)[-1] if c.isprintable())[:160]
        return reason, hashlib.sha256(path.encode()).hexdigest()[:24], name


def pressure62():
    """Standalone probe for the protected runner. Never grant a start or extend a lock."""
    now = int(time.time())
    day = dt.datetime.fromtimestamp(now, ZONE)
    try:
        count = 0
        for delta in range(2 if day.hour == 0 and day.minute < 5 else 1):
            data = read_day(day - dt.timedelta(days=delta), limit=512*1024)
            if data:
                count += sum(row[1] == "busy" and row[0] > now-300 for _, row in events(data[3], now))
        return count >= 3
    except (ValueError, OSError, subprocess.SubprocessError):
        return False


class Collector:
    """One reader per observer. Re-read the last log entry to complete split exceptions."""
    def __init__(self):
        self.days = {}
        self.lock = threading.Lock()
        self.snapshot = {}
        self.next = 0

    def request(self):
        with self.lock:
            if time.monotonic() >= self.next:
                self.next = time.monotonic() + 120
                threading.Thread(target=self.refresh, daemon=True).start()
            return self.snapshot

    def refresh(self):
        try:
            report = self.collect(int(time.time()))
        except (ValueError, OSError, subprocess.SubprocessError):
            return  # Keep the actual time of the last successful observation.
        with self.lock:
            self.snapshot = report

    def collect(self, now):
        today = dt.datetime.fromtimestamp(now, ZONE).date()
        keys = [today - dt.timedelta(days=1), today]
        result = []
        partial = False
        for day in keys:
            inode, pos, found, gap = self.days.get(day, (0, 0, {}, False))
            if day != today and day in self.days and today == getattr(self, "today", None):
                result.extend(row for row in found.values() if row[0] > now-86400)
                partial |= gap
                continue
            data = read_day(day, (inode, pos))
            if not data:
                partial = True
                if day == today:
                    raise ValueError("Aktuelles Log fehlt")
                self.days[day] = (0, 0, {}, True)
                continue
            current, start, end, raw = data
            if inode != current or start != pos:
                found, gap = {}, start != 0
            found = {i:r for i,r in found.items() if i < start and r[0] > now-86400}
            for offset, row in events(raw, now):
                found[start+offset] = row
            if len(found) > 4096:
                found = dict(list(found.items())[-4096:])
                gap = True
            last = raw.rfind(b"\n[")
            pos = max(end-8192, start+last+1)
            self.days[day] = (current, pos, found, gap)
            result.extend(found.values())
            partial |= gap
        self.today = today
        self.days = {d:self.days[d] for d in keys}
        limits = [r[0] for r in result if r[1] == "busy"]
        files = {}
        for at, reason, key, name in sorted(result):
            if key:
                count = files.get(key, {}).get("count", 0)
                files[key] = dict(key=key, name=name, reason=reason, at=at, count=count+1)
        return dict(at=now, partial=partial, limits=len(limits), last=max(limits, default=0),
                    recent=sum(t > now-300 for t in limits), total=len(files),
                    files=sorted(files.values(), key=lambda x:-x["at"])[:100])
