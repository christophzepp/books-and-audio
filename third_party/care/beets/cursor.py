"""Cursor serialization excerpt from beets-flask, resources.py. MIT, see LICENSE."""
from __future__ import annotations
from dataclasses import dataclass
import json


@dataclass
class Cursor:
    """Cursor for paginated queries.

    Contains the datetime and id of the last item in the current page.
    """

    order_by_column: str
    order_by_direction: str

    last_order_by_value: str | None
    last_id: str | None

    def to_string(self) -> str:
        """Convert the cursor to a string representation."""
        s = (
            json.dumps(
                {
                    "c": self.order_by_column,
                    "d": self.order_by_direction,
                    "v": self.last_order_by_value,
                    "i": self.last_id,
                }
            )
            .encode("utf-8")
            .hex()
        )
        return s

    @staticmethod
    def from_string(s: str) -> Cursor:
        """Create a cursor from a string representation."""

        try:
            d = json.loads(bytes.fromhex(s).decode("utf-8"))
            # TODO: Validate the structure of d
            return Cursor(d["c"], d["d"], d.get("v", None), d.get("i", None))
        except Exception:
            raise ValueError(f"Invalid cursor string: {s}")
