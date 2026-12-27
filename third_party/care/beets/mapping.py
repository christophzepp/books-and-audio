"""Album grouping and mapping excerpts from Beets-Flask. MIT, see LICENSE."""
from __future__ import annotations


def __group(item: library.Item) -> tuple[str, str]:
    return (item.albumartist or item.artist, item.album)


def _index_mapping(
    mapping: dict[BeetsItem, BeetsTrackInfo],
    items: list[BeetsItem],
    tracks: list[BeetsTrackInfo],
) -> dict[int, int]:
    """Helper to create an index mapping from items to tracks.

    The mapping of a beets albummatch uses objects, but we dont want
    to send them over redundantly. Convert to an index mapping,
    where first index is in self.items, and second is in self.match.info.tracks

    This is used to serialize the mapping of a candidate state.
    """

    # log.debug(f"items: {[i.title for i in items]}")

    idxs = []
    tdxs = []
    for item, track in mapping.items():
        # log.debug(f"track: {track.index} {track.track_alt} {track.title}")
        # log.debug(f"item: {item.track} {item.title}")

        # compare items via paths, and tracks via full dicts
        # we used to compare via track_id, but this might be None.
        found_idx = found_tdx = None
        for idx, _ in enumerate(items):
            if item.path == items[idx].path:
                found_idx = idx
                break
        for tdx, _ in enumerate(tracks):
            if track == tracks[tdx]:
                found_tdx = tdx
                break
        idxs.append(found_idx)
        tdxs.append(found_tdx)

    if None in idxs or None in tdxs:
        raise ValueError(
            f"Index mapping failed: {idxs=} {tdxs=} {len(items)=} {len(tracks)=}"
        )

    # ignore type for mypy, we have checked that its not None!
    res: dict[int, int] = {idx: tdx for idx, tdx in zip(idxs, tdxs)}  # type: ignore[misc]
    # log.debug(f"Index mapping: {res}")

    return res
