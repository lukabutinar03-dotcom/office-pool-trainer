"""Conservative pocket observations from the end of a tracked ball's path."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from trails import Path, Track

APPROACH = 0.22  # seconds of visible motion towards the pocket
ABSENT = 0.55  # seconds to wait for the ball to roll back out
FRAME_GAP = 0.14  # longest gap with useful evidence that the mouth stayed visible
PocketViews = list[tuple[float, frozenset[int] | None]]


@dataclass(frozen=True)
class PocketEvent:
    time: float
    pocket: int
    kind: str  # "scratch", "pot", or "unknown" when the ball's role is ambiguous


def _starting_cue(paths: list[Path], start: float) -> int | None:
    """The first clear roll belongs to the cue when it leads the other balls and looks white."""
    moving = sorted(paths, key=lambda path: path.rolled)
    if not moving:
        return None
    first = moving[0]
    if first.whiteness < 0.55 or not start - APPROACH <= first.rolled <= start + 0.2 or first.start > start:
        return None
    if len(moving) > 1 and moving[1].rolled - first.rolled < 0.07:
        return None
    return first.track


def _pocket_stays_visible(views: PocketViews, pocket: int, start: float, end: float) -> float | None:
    """First post-disappearance frame, if the camera kept the mouth in view during the wait."""
    relevant = [(t, blocked) for t, blocked in views if start - APPROACH <= t <= end + FRAME_GAP]
    if not relevant or relevant[0][0] > start - APPROACH + FRAME_GAP or relevant[-1][0] < end:
        return None
    previous = relevant[0][0]
    next_frame = None
    for t, blocked in relevant:
        if t - previous > FRAME_GAP or blocked is None or pocket in blocked:
            return None
        if next_frame is None and t > start:
            next_frame = t
        if t >= end:
            return next_frame
        previous = t
    return None


def detect_pockets(
    tracks: list[Track],
    paths: list[Path],
    pockets: list[tuple[float, float, float]],
    views: PocketViews,
    width: float,
    start: float,
    end: float,
) -> tuple[PocketEvent, ...]:
    """Find approaches that reach a calibrated mouth and vanish while the camera sees the pocket."""
    if not width or not pockets or not views:
        return ()
    centres = np.asarray(pockets)[:, :2]
    radii = np.asarray(pockets)[:, 2]
    paths_by_track = {path.track: path for path in paths}
    cue = _starting_cue(paths, start)
    cue_path = paths_by_track.get(cue)
    events = []
    for track in tracks:
        last = track.times[-1]
        if not start <= last < end or track.number not in paths_by_track:
            continue
        position = np.asarray(track.points[-1])
        distance = np.linalg.norm(centres - position, axis=1)
        pocket = int(np.argmin(distance))
        if distance[pocket] > min(radii[pocket], 1.15 * width):
            continue
        approach = np.asarray(
            [p for t, p in zip(track.times, track.points, strict=True) if last - APPROACH <= t]
        )
        if len(approach) < 3:
            continue
        gaps = np.linalg.norm(approach - centres[pocket], axis=1)
        if gaps[0] - gaps[-1] < 0.8 * width or gaps[-2] - gaps[-1] < 0.12 * width:
            continue
        if np.count_nonzero(np.diff(gaps) < -0.08 * width) < 2:
            continue
        first_missing = _pocket_stays_visible(views, pocket, last, last + ABSENT)
        if first_missing is None or first_missing > end:
            continue
        if any(
            last < other.times[0] <= last + ABSENT
            and np.linalg.norm(np.asarray(other.points[0]) - centres[pocket]) <= radii[pocket] + width
            for other in tracks
            if other is not track
        ):
            continue
        if track.number == cue:
            kind = "scratch"
        elif (track.seen and track.whiteness < 0.45) or (cue_path is not None and cue_path.end >= last):
            kind = "pot"
        else:
            kind = "unknown"
        events.append(PocketEvent(first_missing, pocket, kind))
    return tuple(sorted(events, key=lambda event: event.time))
