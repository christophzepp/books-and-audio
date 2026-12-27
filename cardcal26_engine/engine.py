"""Private task projection, format 1 (icalendar 6.3.2).

The replicated fields are JSON-compatible. The caller must supply fresh source
bytes and use the CalDAV ETag as a write precondition. All synchronization
baselines must be retained until both the write and its readback succeed.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date, datetime, timezone

from icalendar import Calendar, Todo
from icalendar.parser import Contentline

FIELDS = ("title", "description", "completed", "due", "priority")
GUARD = "_completion_state"
_UNIQUE = (
    "UID",
    "SUMMARY",
    "DESCRIPTION",
    "STATUS",
    "COMPLETED",
    "PERCENT-COMPLETE",
    "DUE",
    "DTSTART",
    "DURATION",
    "PRIORITY",
    "LAST-MODIFIED",
    "DTSTAMP",
    "SEQUENCE",
)


def _parse(ics):
    calendar = Calendar.from_ical(ics)
    tasks = [part for part in calendar.subcomponents if part.name == "VTODO"]
    if (
        calendar.name != "VCALENDAR"
        or len(tasks) != 1
        or any(part.name not in ("VTIMEZONE", "VTODO") for part in calendar.subcomponents)
    ):
        raise ValueError("Expected a single VTODO, optionally with time zone definitions")
    todo = tasks[0]
    if "RECURRENCE-ID" in todo or todo.errors or any(isinstance(todo.get(key), list) for key in _UNIQUE):
        raise ValueError("Ambiguous, malformed or overridden task")
    uid = todo.get("UID")
    if not uid or any(ord(char) < 32 or ord(char) == 127 for char in str(uid)):
        raise ValueError("Missing or invalid task UID")
    return todo


def task_uid(ics: bytes) -> str:
    return str(_parse(ics)["UID"])


_MODELED_PROPERTIES = {
    "SUMMARY",
    "DESCRIPTION",
    "PRIORITY",
    "DUE",
    "STATUS",
    "COMPLETED",
    "PERCENT-COMPLETE",
}
_HEADER = re.compile(r'^([^;:]+)((?:[^":]|"[^"]*")*):(.*)$')


def _digest(*parts):
    digest = hashlib.sha256()
    for part in parts:
        data = part.encode("utf-8")
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def metadata_guard(ics: bytes) -> dict[str, int]:
    """Fingerprint unmodeled content. Property order and folding are immaterial.

    Compare expected to readback as multisets. A VALARM or VTIMEZONE is a
    coherent unit, so properties from two alarms cannot satisfy one another.
    Raw escaped values distinguish a single category containing a comma from
    two categories. Only opaque digests and multiplicities enter the journal.
    """
    stack = []
    result = []
    unfolded = re.sub(rb"\r?\n[ \t]", b"", ics).decode("utf-8")
    for line in re.split(r"\r\n|\n|\r", unfolded):
        if not line:
            continue
        match = _HEADER.fullmatch(line)
        if not match:
            raise ValueError("Malformed content line in task metadata")
        key, raw_params, raw = match.groups()
        key = key.upper()
        if key == "BEGIN":
            stack.append((raw.upper(), []))
            continue
        if not stack:
            raise ValueError("Task metadata outside a component")
        kind, entries = stack[-1]
        if key == "END":
            if kind != raw.upper():
                raise ValueError("Unbalanced task metadata")
            stack.pop()
            if not stack or (kind == "VTODO" and len(stack) == 1):
                result.extend(entries)
            else:
                stack[-1][1].append(_digest("component", kind, *sorted(entries)))
            continue
        if len(stack) == 1 and key == "PRODID":
            continue
        is_task = len(stack) == 2 and kind == "VTODO"
        if is_task and key in {"DTSTAMP", "LAST-MODIFIED", "SEQUENCE"}:
            continue
        # Parse only the header, retaining escaped opaque property values.
        params = Contentline(key + raw_params + ":_").parts()[1]
        if is_task and key in _MODELED_PROPERTIES:
            for name in sorted(params):
                if key == "DUE" and name in {"TZID", "VALUE"}:
                    continue
                parameter = type(params)({name: params[name]}).to_ical().decode("utf-8")
                entries.append(_digest("parameter", kind, key, parameter))
        else:
            canonical_params = params.to_ical().decode("utf-8")
            entries.append(_digest("property", kind, key, canonical_params, raw))
    if stack:
        raise ValueError("Unclosed component in task metadata")
    return dict(Counter(result))


def _iso(value):
    if isinstance(value, datetime) and value.tzinfo is not None:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _project(todo):
    due = todo.get("DUE")
    if due is not None and (
        not isinstance(due.dt, date) or (due.params.get("TZID") and getattr(due.dt, "tzinfo", None) is None)
    ):
        raise ValueError("Cannot interpret due date or time zone")
    priority = int(todo.get("PRIORITY", 0))
    if not 0 <= priority <= 9:
        raise ValueError("Invalid priority")
    status = str(todo.get("STATUS", "")).upper()
    if status not in ("", "NEEDS-ACTION", "IN-PROCESS", "COMPLETED", "CANCELLED"):
        raise ValueError("Unknown task status")
    pct = int(todo["PERCENT-COMPLETE"]) if "PERCENT-COMPLETE" in todo else None
    if pct is not None and not 0 <= pct <= 100:
        raise ValueError("Invalid completion percentage")
    stamp = todo.get("COMPLETED")
    if stamp is not None and not isinstance(stamp.dt, datetime):
        raise ValueError("Invalid completion time")
    done = status == "COMPLETED" or (not status and (stamp is not None or pct == 100))
    return {
        "title": str(todo.get("SUMMARY", "")),
        "description": str(todo.get("DESCRIPTION", "")),
        "completed": done,
        "due": _iso(due.dt) if due is not None else None,
        "priority": priority or None,
        GUARD: [status, pct, _iso(stamp.dt) if stamp is not None else None],
    }


def project(ics: bytes) -> dict:
    return _project(_parse(ics))


def _due(value):
    if value is None:
        return None
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    if "T" not in value:
        raise ValueError("Invalid due date")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.microsecond:
        raise ValueError("Sub-second due times are unsupported")
    return dt


def _due_change(source, before, now):
    # Some clients serve an all-day DATE as a time of day. Moving it by
    # whole days in that representation should keep the source all-day date.
    if not (source and before and now):
        return now
    original, previous, changed = map(_due, (source, before, now))
    if (
        type(original) is date
        and isinstance(previous, datetime)
        and isinstance(changed, datetime)
        and previous.timetz() == changed.timetz()
    ):
        return (original + (changed.date() - previous.date())).isoformat()
    return now


def merge(base: dict, current: dict, target_before: dict, target_now: dict) -> tuple:
    """Compare each side to its own baseline; return field changes and conflicts."""
    patch, conflicts = {}, []
    for field in FIELDS:
        before, now = target_before[field], target_now[field]
        if before == now:
            continue
        desired = _due_change(base[field], before, now) if field == "due" else now
        if current[field] == desired:
            continue
        if current[field] != base[field] or (
            field == "completed" and current.get(GUARD) != base.get(GUARD)
        ):
            conflicts.append(field)
            continue
        patch[field] = desired
    return patch, conflicts


def _edited_lines(ics, replacements):
    """Replace only top-level task properties; preserve every other content line."""
    groups = []
    for line in ics.splitlines(keepends=True):
        if line.startswith((b" ", b"\t")) and groups:
            groups[-1] += line
        else:
            groups.append(line)

    output, stack, seen = [], [], set()
    for block in groups:
        first = block.split(b"\n", 1)[0].rstrip(b"\r")
        key = re.split(b"[;:]", first, 1)[0].upper()
        if first.upper().startswith(b"BEGIN:"):
            stack.append(first[6:].upper())
        elif first.upper().startswith(b"END:"):
            component = first[4:].upper()
            if not stack or component != stack[-1]:
                raise ValueError("Unbalanced iCalendar resource")
            if stack == [b"VCALENDAR", b"VTODO"]:
                for name, new in replacements.items():
                    if name not in seen and new:
                        output.append(new)
            stack.pop()
        elif stack == [b"VCALENDAR", b"VTODO"] and key in replacements:
            if key in seen:
                raise ValueError("Ambiguous repeated field in calendar text")
            seen.add(key)
            if replacements[key]:
                output.append(replacements[key])
            continue
        output.append(block)
    if stack:
        raise ValueError("Unbalanced iCalendar resource")
    return b"".join(output)


def _property(name, value, params=None):
    if value is None:
        return None
    one = Todo()
    one.add(name, value, parameters=params)
    lines = one.to_ical().split(b"\r\n")
    return b"\r\n".join(lines[1:-2]) + b"\r\n"


def _validated_patch(patch):
    if set(patch) - set(FIELDS) - {GUARD}:
        raise ValueError("Unsupported patch field")
    for field, value in patch.items():
        if field in ("title", "description") and (
            not isinstance(value, str) or "\r" in value or "\0" in value
        ):
            raise ValueError("Invalid task text")
        if field == "completed" and type(value) is not bool:
            raise ValueError("Invalid completion state")
        if field == "priority" and value is not None and (type(value) is not int or not 1 <= value <= 9):
            raise ValueError("Invalid priority")
        if field == "due":
            _due(value)


def apply_patch(ics: bytes, patch: dict) -> bytes:
    """Apply an explicit edit to current bytes, keeping all other user fields."""
    _validated_patch(patch)
    todo = _parse(ics)
    current = _project(todo)
    changes = {key: patch[key] for key in FIELDS if key in patch and patch[key] != current[key]}
    if not changes:
        return ics
    now = datetime.now(timezone.utc).replace(microsecond=0)
    replacements = {}
    for field, prop in (("title", "SUMMARY"), ("description", "DESCRIPTION"), ("priority", "PRIORITY")):
        if field in changes:
            original = todo.get(prop)
            params = dict(original.params) if original is not None else None
            if params and ("ENCODING" in params or "CHARSET" in params):
                raise ValueError("Unsupported encoding in edited text")
            replacements[prop.encode()] = _property(prop, changes[field], params)
    if "due" in changes:
        value = _due(changes["due"])
        original = todo.get("DUE")
        params = dict(original.params) if original is not None else {}
        for generated in ("VALUE", "TZID"):
            params.pop(generated, None)
        if value is not None:
            if "DURATION" in todo:
                raise ValueError("Due date conflicts with existing task duration")
            if isinstance(value, datetime) and value.tzinfo is not None and original is not None:
                old_tz = getattr(original.dt, "tzinfo", None)
                if old_tz is not None:
                    value = value.astimezone(old_tz)
            if "DTSTART" in todo:
                start = todo["DTSTART"].dt
                if (
                    isinstance(start, datetime) != isinstance(value, datetime)
                    or (getattr(start, "tzinfo", None) is None) != (getattr(value, "tzinfo", None) is None)
                    or value <= start
                ):
                    raise ValueError("Due date must be after the start and of the same kind")
        replacements[b"DUE"] = _property("DUE", value, params)
    if "completed" in changes:
        done = changes["completed"]
        replacements[b"STATUS"] = _property("STATUS", "COMPLETED" if done else "NEEDS-ACTION")
        replacements[b"COMPLETED"] = _property("COMPLETED", now if done else None)
        replacements[b"PERCENT-COMPLETE"] = _property("PERCENT-COMPLETE", 100 if done else 0)
    replacements[b"DTSTAMP"] = _property("DTSTAMP", now)
    replacements[b"LAST-MODIFIED"] = _property("LAST-MODIFIED", now)
    if "SEQUENCE" in todo:
        replacements[b"SEQUENCE"] = _property("SEQUENCE", int(todo["SEQUENCE"]) + 1)
    result = _edited_lines(ics, replacements)
    actual = project(result)
    if any(actual[field] != changes[field] for field in changes):
        raise ValueError("Could not verify property edit")
    return result


def new_task(uid: str, fields: dict) -> bytes:
    """Make an initial VTODO with only the explicitly shared projection."""
    if not isinstance(uid, str) or not uid or any(ord(c) < 32 or ord(c) == 127 for c in uid):
        raise ValueError("Invalid new task UID")
    calendar = Calendar()
    calendar.add("VERSION", "2.0")
    calendar.add("PRODID", "-//Private Task Sync//EN")
    todo = Todo()
    todo.add("UID", uid)
    todo.add("DTSTAMP", datetime.now(timezone.utc))
    todo.add("SUMMARY", "")
    calendar.add_component(todo)
    return apply_patch(calendar.to_ical(), fields)
