"""The last few seconds of a camera's frames, so a shot can be played back from them."""

from __future__ import annotations

import bisect
import collections
from itertools import islice
from operator import itemgetter
from typing import Generic, TypeVar

T = TypeVar("T")


class FrameHistory(Generic[T]):
    """Keeps the frames of the last `seconds` seconds and finds the one shown at a given moment."""

    def __init__(self, seconds: float):
        self.seconds = seconds
        self._frames: collections.deque[tuple[float, T]] = collections.deque()  # (timestamp, frame)

    def push(self, timestamp: float, frame: T) -> None:
        self._frames.append((timestamp, frame))
        while self._frames and self._frames[0][0] < timestamp - self.seconds:
            self._frames.popleft()

    def at(self, t: float) -> T | None:
        """The frame that was the newest at time `t`, or None if `t` is before the oldest frame kept."""
        i = bisect.bisect_right(self._frames, t, key=lambda item: item[0])
        return self._frames[i - 1][1] if i else None

    def between(self, start: float, end: float) -> list[tuple[float, T]]:
        """Snapshot a clip, including the frame already visible at its start."""
        key = itemgetter(0)
        first = bisect.bisect_right(self._frames, start, key=key)
        if first and self._frames[first - 1][0] >= start - self.seconds:
            first -= 1
        after = bisect.bisect_right(self._frames, end, key=key)
        return [(max(t, start), frame) for t, frame in islice(self._frames, first, after)]

    def clear(self) -> None:
        self._frames.clear()

    def __len__(self) -> int:
        return len(self._frames)
