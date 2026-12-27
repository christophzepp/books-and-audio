"""Account-scoped, read-only PinePods inventory for rPodder.

Only the selected RSS subscriptions are paged. Never infer a reset from a
missing episode or a missing progress field. The returned URLs are for the
in-memory write guard only. Persist or display identifiers, not signed URLs.
"""
from __future__ import annotations

from pinepods_client import RequestError, _number
from rpodder27 import _url_id


_LIMIT = 100_000
_PAGE = 200


def _account(pine):
    user = pine._ensure_native()
    if type(user) is not int or user <= 1:
        raise RequestError("PinePods benötigt ein persönliches Konto für rPodder.")
    return user


def _feeds(pine, user):
    reply = pine._request("GET", "/api/data/return_pods/" + str(user), native=True)
    try:
        rows = reply["pods"]
        if not isinstance(rows, list) or len(rows) > 10_000:
            raise ValueError()
        seen, result = set(), {}
        for row in rows:
            ident = row["podcastid"]
            if type(ident) is not int or ident <= 0 or ident in seen:
                raise ValueError()
            seen.add(ident)
            if "userid" in row and (type(row["userid"]) is not int or row["userid"] != user):
                raise ValueError()
            youtube = row.get("is_youtube", False)
            if type(youtube) is not bool:
                raise ValueError()
            if youtube:
                continue
            feed = row["feedurl"]
            digest = _url_id(feed)
            # Do not let a third occurrence re-admit an ambiguous subscription.
            result[digest] = None if digest in result else (ident, feed)
        return {key: pair for key, pair in result.items() if pair is not None}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise RequestError("Die Abo-Liste von PinePods ist unvollständig.") from None


def subscriptions(pine):
    """Map unique, exact feed digests to their URLs, without loading episodes."""
    return {key: feed for key, (_, feed) in _feeds(pine, _account(pine)).items()}


def _pages(pine, user, podcast, remaining):
    offset, expected = 0, None
    while True:
        data = pine._request("GET", "/api/data/podcast_episodes", native=True,
                             params=dict(user_id=user, podcast_id=podcast, limit=_PAGE, offset=offset,
                                         sort_by="date", sort_order="desc", filter="all"))
        try:
            rows, total = data["episodes"], data["total"]
            if (not isinstance(rows, list) or type(total) is not int or not 0 <= total <= remaining
                    or expected is not None and total != expected or len(rows) > _PAGE
                    or offset + len(rows) > total or not rows and offset < total
                    or not all(isinstance(row, dict) for row in rows)):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise RequestError("Der PinePods-Bestand ist unvollständig, verändert oder zu groß.") from None
        yield from rows
        expected = total
        offset += len(rows)
        if offset == total:
            break
        del rows, data


def _observe(row, podcast, feed, digest, entries, wanted, seen_ids, seen_urls):
    ident = row["Episodeid"]
    youtube = row["is_youtube"]
    if type(ident) is not int or ident <= 0 or type(youtube) is not bool:
        raise ValueError()
    identity = (youtube, ident)
    if identity in seen_ids:
        raise ValueError()
    seen_ids.add(identity)
    if youtube:
        return
    if "podcastid" in row and (type(row["podcastid"]) is not int or row["podcastid"] != podcast):
        raise ValueError()
    if row.get("feedurl", feed) != feed:
        raise ValueError()
    url = row.get("Episodeurl")
    if url in ("", None):
        return
    media = _url_id(url)
    key = digest, media
    if media in seen_urls:
        entries.pop(key, None)
        return
    seen_urls.add(media)
    duration = row.get("Episodeduration")
    if duration is None or type(duration) is int and duration == 0:
        return
    if type(duration) is not int or not 0 < duration <= 2_147_483_647:
        raise ValueError()
    completed = row["Completed"]
    if type(completed) is not bool:
        raise ValueError()
    raw = row["Listenduration"]
    position = 0 if raw is None else _number(raw)
    # A shorter ad cut must not turn old progress into a completion. A true
    # Completed marker is authoritative even when its historical position
    # falls outside the current duration.
    if not completed and (position > duration or position == 0 and key not in wanted):
        return
    title = row.get("Episodetitle")
    title = title.strip()[:250] if isinstance(title, str) else ""
    entries[key] = dict(feed=feed, episode=url, title=title or "Folge ohne Titel",
                        duration=duration, position=position, completed=completed, id=ident)


def catalog(pine, subscribed, wanted=None):
    """Return matched count and exact personal observations, or fail as a unit.

    Request explicit zero positions for prior bindings and incoming events via
    wanted. Any key absent from the returned inventory is unavailable, not zero.
    """
    user = _account(pine)
    subscribed = set(subscribed)
    wanted = set(wanted or ())
    selected = {k: v for k, v in _feeds(pine, user).items() if k in subscribed}
    entries, seen_ids = {}, set()
    for digest, (podcast, feed) in selected.items():
        seen_urls = set()
        for row in _pages(pine, user, podcast, _LIMIT - len(seen_ids)):
            try:
                _observe(row, podcast, feed, digest, entries, wanted, seen_ids, seen_urls)
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RequestError("PinePods meldet uneindeutige oder unvollständige Folgendaten.") from None
    if selected:
        after = _feeds(pine, user)
        if _account(pine) != user or selected != {k: v for k, v in after.items() if k in subscribed}:
            raise RequestError("Die PinePods-Abos haben sich während der Prüfung geändert.")
    return len(selected), entries
