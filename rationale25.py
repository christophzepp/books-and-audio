"""Live library explanations, port of Powarr media.py explain_media_stream.

Receive model content deltas only within a single, interactive music job.
Display just the plain text reason, never provider metadata, tool calls or
thinking. Final validation, accounting and caching stay in ai22.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import json
import re
import time

ACTIONS = ("discovery_plus_pow_remove_explain", "discovery_plus_pow_remove_advice")
sink = ContextVar("library_explanation", default=None)


@contextmanager
def observe(ops, job):
    last = -1.0

    def progress(text):
        nonlocal last
        now = time.monotonic()
        if now - last < 0.7:
            return
        last = now
        with ops.transaction() as con:
            con.execute(
                "UPDATE jobs SET result=? WHERE id=? AND peer='music22' AND state='running' AND action IN (?,?)",
                (ops.encode({"draft": text}), job, *ACTIONS),
            )

    token = sink.set(progress)
    try:
        yield
    finally:
        sink.reset(token)


# Up to two preceding JSON scalar fields. Exclude all other keys. Never
# search inside strings, provider thinking fields or nested objects.
_PREFIX = re.compile(
    r'^\s*\{\s*(?:(?:"confidence"\s*:\s*[-+0-9.eE]{1,24}|'
    r'"candidate_id"\s*:\s*(?:null|"[a-zA-Z0-9:_-]{1,128}"))\s*,\s*){0,2}'
    r'"reason"\s*:\s*'
)


def visible(text, secret):
    match = _PREFIX.match(text)
    if not match or text[match.end() : match.end() + 1] != '"':
        return ""
    raw = text[match.end() :]
    try:
        value, _pos = json.JSONDecoder().raw_decode(raw)
    except ValueError:
        # Split between characters, not inside a JSON escape.
        try:
            value = json.loads(raw + '"')
        except ValueError:
            return ""
    if not value or not value.isprintable() or (secret and secret in value):
        return ""
    from ai22 import _clean

    if secret:
        for i in range(min(len(secret) - 1, len(value)), 0, -1):
            if value.endswith(secret[:i]):
                value = value[:-i]
                break
    # Keep a not-yet-complete token out until we can filter it.
    return _clean(value.rpartition(" ")[0]).strip()


class Live:
    def __init__(self, protocol, secret):
        self.push = sink.get()
        self.proto = protocol
        self.secret = secret
        self.offset = 0
        self.body = ""
        self.last = ""

    def update(self, data):
        if not self.push:
            return
        try:
            end = data.rfind(b"\n", self.offset)
            if end < self.offset:
                return
            segment = data[self.offset : end]
            self.offset = end + 1
            for line in segment.splitlines():
                if not line or line.startswith(b":"):
                    continue
                if self.proto == "ollama":
                    piece = json.loads(line).get("message", {}).get("content")
                elif line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                    choices = json.loads(line[5:]).get("choices")
                    piece = choices[0]["delta"].get("content") if choices else None
                else:
                    continue
                if piece:
                    self.body += piece
                    if len(self.body) > 8192:
                        self.push = None
                        return
            display = visible(self.body, self.secret)
            if display and display != self.last:
                self.push(display)
                self.last = display
        except Exception:
            # Preview failure cannot initiate an additional provider call.
            self.push = None
