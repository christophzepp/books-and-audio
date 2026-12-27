"""Importarr takeout._skip_reason and AI Import resolver behavior.

Chunk the output of the original candidates.build_candidates. Every model call
still goes through the assigned provider, redaction and external data grants.
Neither a relative file name nor a heuristic classification grants write access.
"""

import re
import time
from pathlib import PurePosixPath

from music_audio import Review, relative


def identity(tags):
    pairs = []
    for field, name in (
        ("musicbrainz_albumid", "Ausgabe"),
        ("musicbrainz_trackid", "Aufnahme"),
        ("musicbrainz_releasetrackid", "Titel"),
    ):
        val = tags.get(field)
        if isinstance(val, str) and re.fullmatch(
            r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", val
        ):
            pairs.append(name + " " + val)
    return " · ".join(pairs)


def source_name(folder, name):
    """Only share the release directory and the within-release file name.
    Never resolve against a host path or include a client path prefix.
    """
    child = relative("/" + name, "/")
    if folder:
        album = PurePosixPath(folder).name
        relative("/" + album, "/")
        child = PurePosixPath(album) / child
    return " › ".join(child.parts)[:360]


def full_gap(db, api, ctx, item):
    """Keep the saved gap list compact. Regenerate full release candidates
    on demand and compare the prior score, identity, ranking and edition first.
    """
    from imports25 import settings

    if not settings(db)["full_list"]:
        return item
    import imports23_matches as m
    from imports24 import options
    from music_batch import check_window

    check_window(ctx)
    albums, tracks = m.catalog(api, item["artist_id"])
    owner = next((r for r in tracks if r["id"] == item["track_id"]), None)
    if not owner or owner.get("hasFile") or owner.get("trackFileId"):
        raise Review("Fehlender Titel inzwischen geändert. Lücken neu prüfen.")
    rows, *_ = m.artist_gaps(
        item["artist_id"],
        albums,
        tracks,
        [(owner["albumId"], owner["id"])],
        db.get("imports23_options", m.OPTIONS)["similarity"],
        0,
        dict(options(db), gap_size=None),
    )
    if (
        len(rows) != 1
        or rows[0]["choices"][: len(item["choices"])] != item["choices"]
        or any(
            rows[0].get(k) != item.get(k)
            for k in ("title", "track_id", "artist_id", "album", "duration", "number", "type")
        )
    ):
        raise Review("Katalog geändert. Lücken vor der KI-Prüfung erneut abgleichen.")
    return dict(item, choices=rows[0]["choices"], complete_set=True)


def model_pages(ctx, task, item, options, call):
    """Avoid truncation and accidental cross-batch candidate matches.
    Multiple credible nominations require another human decision. No negative
    result is inferred from incomplete or ambiguous model responses.
    """
    rows = item["choices"]
    if len(set(r["id"] for r in rows)) != len(rows):
        raise Review("Mehrdeutige Titel-IDs in der Kandidatenliste.")
    started = time.monotonic()
    pages = []
    for offset in range(0, len(rows), 49):
        if time.monotonic() - started > 120 or not ctx.get("media_allowed", lambda: True)():
            raise Review("Zeitlimit für die Kandidatenauswertung erreicht.")
        page = call(ctx, task, dict(item, choices=rows[offset : offset + 49]), options)
        pages.append(page)
        if time.monotonic() - started > 120:
            raise Review("Zeitlimit für die Kandidatenauswertung erreicht.")
    selected = [r for r in pages if r["decision"] == "apply"]
    if len(selected) == 1 and all(r["decision"] in ("apply", "skip") for r in pages):
        chosen = selected[0]
        # An action may have been unambiguous in its individual request,
        # while another group also contains a plausible exact match.
        if sum(r.get("score") == 100 and not r.get("conflict") and not r.get("existing") for r in rows) > 1:
            chosen = dict(chosen, mode="review")
        return dict(chosen, pages=len(pages))
    skipped = all(r["decision"] == "skip" for r in pages)
    return dict(
        pages=len(pages),
        decision="skip" if skipped else "needs_review",
        recommended=None,
        confidence=None,
        mode="review",
        cached=all(r["cached"] for r in pages),
        reason="Keine passende Aufnahme in allen Gruppen."
        if skipped
        else "Keine gemeinsame eindeutige Empfehlung. Gruppen einzeln prüfen.",
    )
