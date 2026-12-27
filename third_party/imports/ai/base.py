"""MatchCandidate from aschulenberg/lidarr-ai-import. See sources.json."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MatchCandidate:
    """One possible (album release, track) home for a file, across the artist's
    whole discography - not just the album Lidarr originally guessed. This is what
    lets the AI see "this song exists as a Single, on an EP, AND on the Album"
    side by side instead of only seeing one of them."""

    index: int
    album_id: int
    album_title: str
    album_type: str  # Album / EP / Single / Broadcast / Other
    release_id: int
    release_title: str
    release_date: str | None
    track_id: int
    track_title: str
    track_number: int | None
    disc_number: int | None
    duration_seconds: float | None
    rejections: list[str] = field(default_factory=list)

    def duration_delta(self, file_duration: float | None) -> float | None:
        if file_duration is None or self.duration_seconds is None:
            return None
        return round(abs(file_duration - self.duration_seconds), 2)

    def to_prompt_dict(self, file_duration: float | None) -> dict:
        return {
            "candidate_index": self.index,
            "album_title": self.album_title,
            "album_type": self.album_type,
            "release_title": self.release_title,
            "release_date": self.release_date,
            "track_title": self.track_title,
            "track_number": self.track_number,
            "disc_number": self.disc_number,
            "track_duration_seconds": self.duration_seconds,
            "duration_delta_seconds": self.duration_delta(file_duration),
            "lidarr_rejection_reasons": self.rejections or None,
        }
