"""Opt-in match-review logs. Port of Powarr llm_match_log and
backend/app/api/v1/imports.py export_llm_match_log_csv at fd876703.

Capture only the visible model response in a matcher's call context.
The provider transport, credentials, internal IDs and model thinking are never
part of the export. An existing cache hit cannot produce a model transcript.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import re
import time

from music_audio import Review

active = ContextVar("match_replay", default=None)
COLUMNS = (
    "id",
    "created_at",
    "failed_import_id",
    "site",
    "source_app",
    "model",
    "scaffold_version",
    "prompt_hash",
    "release_title",
    "candidate_title",
    "context",
    "det_summary",
    "evidence_artist_ok",
    "evidence_album_ok",
    "raw_reply",
    "parse_ok",
    "agrees",
    "confidence_adjustment",
    "enforced",
    "latency_ms",
    "resolution",
    "resolved_at",
    "system",
    "prompt",
    "score",
    "confidence",
)
TTL = 90 * 86400
BATCH = 40


@contextmanager
def observe(enabled):
    values = {}
    handle = active.set(values if enabled else None)
    try:
        yield values
    finally:
        active.reset(handle)


def capture(system, prompt, text, key, model, route):
    """Keep the original response bytes as text. Never reconstruct a cached reply."""
    box = active.get()
    if box is None or route == "second":
        return
    box.clear()
    if not isinstance(text, str) or not text or len(text) > 8192:
        return
    from ai22 import _PRIVATE

    try:
        if len(text.encode()) > 8192:
            return
        output = json.loads(text)
        if not isinstance(output, dict) or set(output) - {"reason", "confidence", "candidate_id"}:
            return
        if any(isinstance(v, (dict, list)) for v in output.values()):
            return
        decoded = "\n".join(str(v) for v in output.values())
        decoded.encode()
        inputs = json.loads(prompt)
    except (ValueError, RecursionError):
        return
    # Match the raw model output to the permitted input only. Diagnostic
    # tool results are never included in the replay log.
    if not isinstance(inputs, dict) or set(inputs) - {"title", "candidates", "context"}:
        return
    combined = "\n".join([text, decoded, system, prompt])
    if (
        len(combined.encode()) > 24576
        or key
        and key in combined
        or _PRIVATE.search(decoded)
        or re.search(r"(?i)<(?:think|reasoning|analysis|tool)|\\u0000", combined)
        or not all(c.isprintable() or c in "\n\r\t" for c in decoded)
    ):
        return
    box.update(
        prompt=prompt,
        system=system,
        model=model,
        raw_reply=text,
        prompt_hash=hashlib.sha256((system + "\n" + prompt).encode()).hexdigest(),
        release_title=inputs.get("title", ""),
        context=inputs.get("context", ""),
        candidate_title=next(
            (
                x.get("title", "")
                for x in inputs.get("candidates", [])
                if isinstance(x, dict) and x.get("id") == "c1"
            ),
            "",
        ),
    )


def schema(db):
    db.db.execute("""CREATE TABLE IF NOT EXISTS replay25(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER, service TEXT, scope TEXT,
        assessment TEXT, payload TEXT)""")


def store(db, ctx, event, content):
    if not content:
        return
    schema(db)
    payload = dict(
        content,
        created_at=event["at"],
        failed_import_id=event.get("queue") or "",
        site=event["route"],
        source_app=event["service"],
        scaffold_version=event["version"],
        parse_ok=event["parse_ok"],
        agrees=event["agrees"],
        enforced=event["enforced"],
        latency_ms=event["latency_ms"],
        score=event["score"],
        confidence=event["confidence"],
    )
    if event["service"] == "lidarr" and payload["candidate_title"]:
        from third_party.discovery import powarr

        checks = powarr.music_title_checks(payload["release_title"], payload["candidate_title"])
        if checks:
            payload.update(evidence_artist_ok=checks["artist"], evidence_album_ok=checks["album"])
    payload["det_summary"] = f"heuristic={event['score']:.2f}"
    sealed = ctx["seal"](json.dumps(payload, ensure_ascii=False))
    with db.db:
        db.db.execute(
            "INSERT INTO replay25(at,service,scope,assessment,payload) VALUES(?,?,?,?,?)",
            (event["at"], event["service"], event["scope"], event["id"], sealed),
        )
        db.db.execute(
            "DELETE FROM replay25 WHERE at<=? OR seq IN "
            "(SELECT seq FROM replay25 ORDER BY seq DESC LIMIT -1 OFFSET 500)",
            (int(time.time()) - TTL,),
        )


def purge(db, service, scope):
    schema(db)
    db.db.execute("DELETE FROM replay25 WHERE service=? AND scope=?", (service, scope))


def export(db, ctx, service, scope, params):
    from discovery23_accuracy import recent, reconcile

    schema(db)
    cursor = params.get("before", 0)
    if type(cursor) is not int or not 0 <= cursor < 2**63:
        raise Review("Ungültige Exportseite")
    records = recent(db, ctx)
    reconcile(db, records)
    labels = {x["id"]: x for x in records if x["scope"] == scope and x["service"] == service}
    result = []
    saved = db.db.execute(
        """SELECT seq,assessment,payload FROM replay25
        WHERE service=? AND scope=? AND at>? AND (?=0 OR seq<?)
        ORDER BY seq DESC LIMIT ?""",
        (service, scope, int(time.time()) - TTL, cursor, cursor, BATCH + 1),
    ).fetchall()
    for seq, ident, raw in saved[:BATCH]:
        item = json.loads(ctx["unseal"](raw))
        outcome = labels.get(ident, {})
        item.update(
            id=seq, resolution=outcome.get("resolution") or "", resolved_at=outcome.get("resolved_at", "")
        )
        result.append([item.get(k, "") for k in COLUMNS])
    return {
        "columns": list(COLUMNS),
        "rows": result,
        "before": saved[BATCH - 1][0] if len(saved) > BATCH else 0,
    }
