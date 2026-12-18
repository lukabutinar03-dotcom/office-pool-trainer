"""Ball trails on the shot replay: the path each ball has rolled so far, the cue ball's in white.

The shot detector finds the balls on every table frame (see shots.py). `Trails.add` links them from frame to
frame into tracks, one per ball. Each track expects its ball where it would be had it rolled on as it was
rolling, and takes a ball found within `MAX_JUMP` ball widths of there, plus as far as it would have rolled
while it was not seen (it may have bounced off a cushion). A track seen only once does not know its ball's
speed yet, so it takes a ball as far away as the fastest ball rolls (a break), or the ball would start a new
track on every frame while it is fast. Competing matches are scored together, using predicted position,
whiteness and visible pigment. A track can wait for a better sighting instead of claiming an expensive match.
A fast ball briefly hidden at a possible contact can resume on a deflected path.
A ball hidden for longer than `LOST` seconds starts a new track when it shows again. Positions older than
`keep` seconds are dropped, like the camera pictures (None keeps them all).

A ball rolling fast is blurred into a streak, which is not found as a ball; without the streaks its trail
stopped where it was last found while it was fast, and caught up only where it slowed down (#40). A streak
goes with a track like a ball does, by its middle, but a round ball goes first and its colour does not count
(blurred, it is the cloth's in part). A ball hit hard from where it lay can be further from there in the next
frame than `MAX_JUMP` allows a ball not yet rolling: a streak whose line runs within `ALONG` ball widths of
where a ball lost in the last `HIT` seconds was last found goes on with its track, as far as the fastest ball
rolls.

The live app labels a cue ball when the same track is clearly the whitest ball for consecutive frames.
Strong whiteness can confirm that track or correct a tentative label. Position and velocity have more
weight than whiteness on the labeled track. A cue ball out of sight keeps its track briefly and has
no live label until a plausible match returns. Replays snapshot the cue identity at playback start.

While a shot is replayed, every picture gets the tracks from the clip's start up to its own moment drawn
over it (`paths`, `draw`). A trail needs several consistent steps spanning at least `MOVED` ball widths.
The cue ball's trail is white, the others' orange. Callers without live cue tracking use the clip-based
colour and first-motion heuristic in `mark_cue_ball`.
"""

from __future__ import annotations

import bisect
import itertools
import threading
from dataclasses import dataclass, field, replace
from math import hypot

import cv2
import numpy as np
from frames import Frame
from pocket_events import APPROACH, PocketEvent, PocketViews, detect_pockets
from scipy.optimize import linear_sum_assignment
from shots import MAX_JUMP, Balls

FASTEST = 175.0  # ball widths a second (10 m/s, a hard break): no ball rolls faster
LOST = 0.5  # seconds a ball may be hidden and still go on with its track
COLOUR = 10.0  # ball widths that a whiteness difference of 1 counts as, when pairing balls with tracks
PIGMENT_COST = 2.5  # distance penalty for BGR hue differences
UNSEEN_COST = 7.0  # prefer a missing observation to a match with this cost
STREAK = 0.5  # ball widths a streak counts as further away than a ball, when pairing them with tracks
ALONG = 1.0  # ball widths a ball lost may be from the line of a streak that goes on with its track
HIT = 0.1  # seconds a ball may have been lost for its track to go on with a streak on its line
CONTACT_GAP = 0.15  # seconds a predicted contact can help recover a track
CONTACT_SPEED = 14.0  # ball widths per second, above ordinary centre jitter
MOVED = 1.0  # ball widths a ball must roll to get a trail
MOTION_STEPS = 3  # successive advances before a track's displacement counts as a roll
WHITE_LEAST = 0.4  # the cue ball is at least this white (see Balls.whiteness)
WHITE_MARGIN = 0.1  # how much less white than the whitest ball the cue ball, or a piece of its track, may be
CUE_SEED_WHITE = 0.50  # whiteness includes brightness as well as saturation
CUE_CONFIRMED_WHITE = 0.85  # stronger evidence can settle or correct a tentative cue assignment
CUE_SEED_MARGIN = 0.15  # how much whiter it must be than the next candidate
CUE_SEED_FRAMES = 3
CUE_COLOUR_COST = 2.0  # after identification, prefer motion to changes in whiteness
CUE_AMBIGUITY = 0.35  # ball widths between two competing matches after an occlusion

CUE_COLOUR = (255, 255, 255)  # BGR: white
OTHER_COLOUR = (0, 170, 255)  # BGR: the screen's replay orange, rgb(255 170 0)
THICKNESS = 0.3  # of a ball's width
OPACITY = 0.75
SUBPIXEL = 4  # bits of sub-pixel precision for drawing


@dataclass
class Track:
    """One ball's positions: times, and points in picture widths (x and y both divided by the width), with
    its whiteness in each frame (None where it was a streak)."""

    times: list[float] = field(default_factory=list)
    points: list[tuple[float, float]] = field(default_factory=list)
    whites: list[float | None] = field(default_factory=list)
    white: float = 0.0  # sum of `whites`
    seen: int = 0  # how many of `whites` are not None
    number: int = 0  # never used again for another track of the same `Trails`
    cue_since: float | None = None  # when this track earned the cue label
    known_other: bool = False  # seen alongside the confirmed cue ball
    pigment: np.ndarray | None = None  # running estimate from recent clear sightings
    recovered_velocity: np.ndarray | None = None

    @property
    def whiteness(self) -> float:
        """How white its ball is, 0 when it was only ever a streak."""
        return self.white / self.seen if self.seen else 0.0

    def add(
        self, t: float, point: tuple[float, float], white: float | None, pigment: np.ndarray | None = None
    ) -> None:
        self.times.append(t)
        self.points.append(point)
        self.whites.append(white)
        self.recovered_velocity = None
        if white is not None:
            self.white += white
            self.seen += 1
        if pigment is not None:
            self.pigment = pigment if self.pigment is None else 0.75 * self.pigment + 0.25 * pigment

    def trim(self, oldest: float) -> None:
        """Forget the positions from before `oldest`."""
        n = bisect.bisect_left(self.times, oldest)
        if n:
            gone = [w for w in self.whites[:n] if w is not None]
            self.white -= sum(gone)
            self.seen -= len(gone)
            del self.times[:n], self.points[:n], self.whites[:n]

    def velocity(self, fastest: float) -> np.ndarray:
        """Picture widths a second, at most `fastest`."""
        v = self.recovered_velocity
        if v is None:
            dt = self.times[-1] - self.times[-2] if len(self.times) >= 2 else 0.0
            if dt <= 0:
                return np.zeros(2)
            v = np.subtract(self.points[-1], self.points[-2]) / dt
        speed = float(np.linalg.norm(v))
        return v if speed <= fastest else v * (fastest / speed)


def _contact_prediction(
    origin: np.ndarray,
    velocity: np.ndarray,
    speed: float,
    elapsed: float,
    width: float,
    neighbours: np.ndarray,
    points: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Distances to a plausible outgoing path, contact position and time since contact."""
    if not len(neighbours):
        return None
    heading = velocity / speed
    offsets = neighbours - origin
    along = offsets @ heading
    across = offsets - along[:, None] * heading
    radius = 1.05 * width
    inset = radius**2 - np.sum(across**2, axis=1)
    travel = along - np.sqrt(np.maximum(inset, 0))
    possible = (inset >= 0) & (travel > 0) & (travel <= speed * elapsed)
    if not possible.any():
        return None
    first = int(np.argmin(np.where(possible, travel, np.inf)))
    contact = origin + travel[first] * heading
    normal = (neighbours[first] - contact) / radius
    # Equal-sized balls transfer the velocity into the contact. Leave room for
    # uncertainty in the observed centres and speed, especially in a tight rack.
    outgoing = velocity - np.dot(velocity, normal) * normal
    off_contact = points - contact
    remaining = elapsed - travel[first] / speed
    outgoing_speed = float(np.linalg.norm(outgoing))
    if outgoing_speed < width:
        return np.linalg.norm(off_contact, axis=1), contact, remaining
    direction = outgoing / outgoing_speed
    furthest = min(speed, 1.5 * outgoing_speed) * remaining
    projected = np.clip(off_contact @ direction, 0, furthest)
    return np.linalg.norm(off_contact - projected[:, None] * direction, axis=1), contact, remaining


@dataclass(frozen=True)
class Path:
    """A ball's trail: points in picture widths, its first and last time, and whether it is the cue ball's."""

    points: np.ndarray  # shape (n, 2)
    start: float
    end: float
    whiteness: float
    cue: bool = False
    track: int = 0  # which track it comes from, the same for every picture of a replay
    rolled: float = 0.0  # when the first confirmed roll reached `MOVED` ball widths


def _roll_point(points: np.ndarray, distance: float) -> int | None:
    """Find the first ball-width advance backed by several movements in the same general direction."""
    if len(points) <= MOTION_STEPS or hypot(*np.ptp(points, axis=0)) < distance:
        return None

    step_distance = distance / (2 * MOTION_STEPS)  # Leave room for short rolls with unequal steps.
    origin_x, origin_y = previous_x, previous_y = points[0]
    heading_x = heading_y = 0.0
    steps = 0
    crossed: int | None = None
    for i, (x, y) in enumerate(points[1:], 1):
        dx, dy = x - previous_x, y - previous_y
        # A slow ball can accumulate a step over several samples. Compare each step with the
        # run's initial heading so a loop of nearby centres cannot turn a little at a time.
        if hypot(dx, dy) >= step_distance:
            if dx * heading_x + dy * heading_y <= 0:
                origin_x, origin_y = previous_x, previous_y
                heading_x, heading_y = dx, dy
                steps, crossed = 0, None
            steps += 1
            previous_x, previous_y = x, y
        if hypot(x - origin_x, y - origin_y) < distance:
            crossed = None
            continue
        if crossed is None:
            crossed = i
        if steps >= MOTION_STEPS:
            return crossed
    return None


class Trails:
    """The tracks of the balls on the table, for drawing their trails on the replay. Thread-safe: frames are
    added on the table feed's reader thread and drawn on the web server's."""

    def __init__(self, keep: float | None = 30.0, *, track_cue: bool = False):
        self.keep = keep  # seconds of positions kept, None for all
        self._lock = threading.Lock()
        self._tracks: list[Track] = []
        self._numbers = itertools.count(1)
        # The numbers of the cue ball's tracks in the replay last shown, by its (start, whole). Read and set
        # whole, without the lock `add` needs.
        self._cue: tuple[tuple[float, float], set[int]] | None = None
        self.ball_width = 0.0  # in picture widths, from the last frame with balls
        self.track_cue = track_cue
        self._cue_track: Track | None = None
        self._cue_confirmed = False
        self._cue_seed: tuple[int, int] | None = None
        self._previous_frame: float | None = None

    def add(self, t: float, balls: Balls) -> int | None:
        """Track the balls and streaks and return the index of the cue ball if it is visible."""
        with self._lock:
            previous = self._previous_frame
            self._previous_frame = t
            if self._cue_track is not None and (
                not self._cue_track.times or t - self._cue_track.times[-1] > LOST
            ):
                self._cue_track = None
                self._cue_confirmed = False
                self._cue_seed = None
            if self.keep is not None:
                for track in self._tracks:
                    track.trim(t - self.keep)
                self._tracks = [tr for tr in self._tracks if tr.times]
            if not balls.picture_width:
                self._cue_seed = None
                return None
            if balls.width:
                self.ball_width = balls.width / balls.picture_width
            width = self.ball_width
            clear = np.delete(np.arange(len(balls)), sorted(balls.blurred))
            n = len(clear)  # the balls, then the streaks
            points = np.concatenate((balls.centres[clear], balls.streaks)) / balls.picture_width
            if not len(points) or not width:
                self._cue_seed = None
                return None
            whites: list[float | None] = [float(w) for w in balls.whiteness[clear]] + [None] * len(
                balls.streaks
            )
            colours = np.concatenate((balls.whiteness[clear], np.zeros(len(balls.streaks))))
            extra = np.where(np.arange(len(points)) < n, 0.0, STREAK)
            pigments = np.full((len(points), 3), np.nan)
            if len(balls.pigments):
                pigments[:n] = balls.pigments[clear]
                pigments[np.flatnonzero(np.isin(clear, list(balls.near_occlusion)))] = np.nan
            clear_pigment = np.isfinite(pigments).all(axis=1)
            active_tracks, match_costs = [], []
            recoveries: dict[int, tuple[np.ndarray, np.ndarray, float, float]] = {}
            unresolved_cue: set[int] = set()
            for i, track in enumerate(self._tracks):
                hidden = t - track.times[-1]
                if hidden > LOST:
                    continue
                if len(track.times) >= 2:
                    velocity = track.velocity(FASTEST * width)
                    expected = np.asarray(track.points[-1]) + velocity * hidden
                    speed = float(np.linalg.norm(velocity))
                else:  # seen once: its ball may be rolling at any speed, in any direction
                    expected = np.asarray(track.points[-1])
                    speed = FASTEST * width
                reach = width * MAX_JUMP + speed * hidden
                distances = np.linalg.norm(points - expected, axis=1)
                distance_scale = width
                if len(track.times) == 1 and track.times[-1] == previous:
                    # With only one sighting there is no velocity to extrapolate. At low FPS,
                    # a legal first step can otherwise cost more than leaving the track unmatched.
                    distance_scale = max(width, speed * hidden / (UNSEEN_COST - 1))
                straight_cost = distances / distance_scale
                if (
                    len(track.times) >= 3
                    and track.times[-1] != previous
                    and hidden <= CONTACT_GAP
                    and speed >= CONTACT_SPEED * width
                    and track.times[-1] - track.times[-3] <= CONTACT_GAP
                    and np.dot(np.subtract(track.points[-2], track.points[-3]), velocity)
                    >= 0.35 * width * speed
                ):
                    seen = track.times[-1]
                    neighbours = []
                    for other in self._tracks:
                        if other is track:
                            continue
                        at = bisect.bisect_right(other.times, seen) - 1
                        if at >= 0 and seen - other.times[at] <= HIT and other.whites[at] is not None:
                            neighbours.append(other.points[at])
                    deflection = _contact_prediction(
                        np.asarray(track.points[-1]),
                        velocity,
                        speed,
                        hidden,
                        width,
                        np.asarray(neighbours),
                        points,
                    )
                    if deflection is not None:
                        deflected_distances, contact, since_contact = deflection
                        deflected_cost = deflected_distances / width
                        recovered = (deflected_cost <= 1.25) & (deflected_cost < straight_cost + 1)
                        recoveries[i] = (recovered, contact, since_contact, speed)
                        straight_cost = np.where(recovered, 0.6 * deflected_cost, straight_cost + 1)
                        distances = np.where(recovered, deflected_distances, distances)
                is_cue = track is self._cue_track
                weight = CUE_COLOUR_COST if is_cue else COLOUR
                colour = weight * np.abs(colours - track.whiteness) if track.seen else np.zeros(len(points))
                colour[n:] = 0.0  # a streak's colour is partly the cloth's
                costs = straight_cost + colour + extra
                if track.pigment is not None and not is_cue:
                    costs[clear_pigment] += PIGMENT_COST * np.linalg.norm(
                        pigments[clear_pigment] - track.pigment, axis=1
                    )
                if is_cue and track.times[-1] != previous:
                    # The predicted position still moves while hidden, but a long gap must not
                    # let the cue jump to an unrelated ball on the other side of the table.
                    reach = min(reach, width * (MAX_JUMP + 1))
                    candidates = np.flatnonzero(distances[:n] <= reach)
                    if len(candidates) > 1:
                        nearly_tied = candidates[costs[candidates] - costs[candidates].min() < CUE_AMBIGUITY]
                        if len(nearly_tied) > 1:
                            unresolved_cue.update(nearly_tied)
                            distances[:n] = np.inf
                active_tracks.append(i)
                match_costs.append(np.where(distances <= reach, costs, np.inf))
            pairs = []
            if active_tracks:
                # Dummy columns let any track go unmatched. A cheap local pair can no
                # longer steal the only plausible observation for a neighbouring track.
                unmatched = np.full((len(active_tracks), len(active_tracks)), UNSEEN_COST)
                rows, columns = linear_sum_assignment(np.column_stack((match_costs, unmatched)))
                pairs = [
                    (active_tracks[row], j) for row, j in zip(rows, columns, strict=True) if j < len(points)
                ]
            taken_tracks, taken_balls = set(), set()
            observed = {}
            for i, j in pairs:
                taken_tracks.add(i)
                taken_balls.add(j)
                track = self._tracks[i]
                track.add(t, tuple(points[j]), whites[j], pigments[j] if clear_pigment[j] else None)
                if i in recoveries:
                    recovered, contact, since_contact, incoming_speed = recoveries[i]
                    if recovered[j]:
                        # The next frame should extrapolate from the new motion rather
                        # than estimate a velocity across the incoming and outgoing legs.
                        velocity = (points[j] - contact) / max(since_contact, 1 / FASTEST)
                        speed = float(np.linalg.norm(velocity))
                        track.recovered_velocity = (
                            velocity if speed <= incoming_speed else velocity * (incoming_speed / speed)
                        )
                if self.track_cue and j < n:
                    observed[j] = track
            # A ball hit hard from where it lay: its first streak, on its way, further than MAX_JUMP.
            pairs = []
            for j in range(n, len(points)):
                if j in taken_balls:
                    continue
                for i, track in enumerate(self._tracks):
                    hidden = t - track.times[-1]
                    if i in taken_tracks or hidden > HIT:
                        continue
                    away = points[j] - np.asarray(track.points[-1])
                    distance = float(np.linalg.norm(away))
                    direction = balls.directions[j - n]
                    off_line = abs(float(away[0] * direction[1] - away[1] * direction[0]))
                    if distance <= width * MAX_JUMP + FASTEST * width * hidden and off_line <= ALONG * width:
                        pairs.append((distance, i, j))
            pairs.sort()
            for _, i, j in pairs:  # the nearest first
                if i in taken_tracks or j in taken_balls:
                    continue
                taken_tracks.add(i)
                taken_balls.add(j)
                self._tracks[i].add(t, tuple(points[j]), None)
            for j in range(len(points)):
                # An existing object track can still claim an ambiguous detection. Starting
                # another track for it here would let it outbid the cue on the next clear frame.
                if j not in taken_balls and j not in unresolved_cue:
                    track = Track(number=next(self._numbers))
                    track.add(t, tuple(points[j]), whites[j], pigments[j] if clear_pigment[j] else None)
                    self._tracks.append(track)
                    if self.track_cue and j < n:
                        observed[j] = track
            cue = self._identify_cue(t, observed, colours) if self.track_cue else None
            return None if cue is None else int(clear[cue])

    def _identify_cue(self, t: float, observed: dict[int, Track], whites: np.ndarray) -> int | None:
        current = next((i for i, track in observed.items() if track is self._cue_track), None)
        if self._cue_track is not None and current is None:
            self._cue_seed = None
            return None

        if not self._cue_confirmed:
            candidate = self._cue_candidate(observed, whites)
            if candidate is not None:
                track = observed[candidate]
                if track is not self._cue_track:
                    if self._cue_track is not None:
                        self._cue_track.cue_since = None
                    track.cue_since = t
                    self._cue_track = track
                self._cue_confirmed = all(
                    white is not None and white >= CUE_CONFIRMED_WHITE
                    for white in track.whites[-CUE_SEED_FRAMES:]
                )
                current = candidate

        if self._cue_confirmed:
            for i, other in observed.items():
                if i != current:
                    other.known_other = True
        return None if current is None else int(current)

    def _cue_candidate(self, observed: dict[int, Track], whites: np.ndarray) -> int | None:
        # A tentative label can be corrected while that ball is visible. A confirmed cue
        # keeps its identity through tint changes even when a stripe becomes brighter.
        threshold = CUE_SEED_WHITE if self._cue_track is None else CUE_CONFIRMED_WHITE
        candidates = sorted((whites[i], i) for i, track in observed.items() if not track.known_other)
        prior = self._cue_seed
        self._cue_seed = None
        if not candidates or candidates[-1][0] < threshold:
            return None
        white, i = candidates[-1]
        if len(candidates) > 1 and white - candidates[-2][0] < CUE_SEED_MARGIN:
            return None
        number = observed[i].number
        consecutive = prior[1] + 1 if prior is not None and prior[0] == number else 1
        if consecutive < CUE_SEED_FRAMES:
            self._cue_seed = (number, consecutive)
            return None
        return i

    def snapshot(self, start: float, end: float) -> Trails:
        """Copy the tracks that overlap a clip for drawing after the live tracks have moved on."""
        snapshot = Trails(track_cue=self.track_cue)
        with self._lock:
            snapshot.ball_width = self.ball_width
            snapshot._tracks = [
                replace(
                    track, times=track.times.copy(), points=track.points.copy(), whites=track.whites.copy()
                )
                for track in self._tracks
                if track.times and track.times[0] <= end and track.times[-1] >= start
            ]
        return snapshot

    def cue_tracks(self, end: float) -> frozenset[int]:
        """Snapshot the cue decisions made by the end of a clip."""
        with self._lock:
            return frozenset(t.number for t in self._tracks if t.cue_since is not None and t.cue_since <= end)

    def pocket_events(
        self, pockets: list[tuple[float, float, float]], views: PocketViews, start: float, end: float
    ) -> tuple[PocketEvent, ...]:
        """Check tracked disappearances while the calibrated pocket mouths stayed visible."""
        snapshot = self.snapshot(start - 2 * APPROACH, views[-1][0] if views else end)
        paths, _ = snapshot._paths(start - 2 * APPROACH, end)
        return detect_pockets(snapshot._tracks, paths, pockets, views, snapshot.ball_width, start, end)

    def paths(
        self,
        start: float,
        end: float,
        whole: float | None = None,
        *,
        cue_tracks: frozenset[int] | None = None,
    ) -> list[Path]:
        """The trails from `start` to `end` for confirmed rolls, cue ball
        last (so it is drawn on top). With live cue tracking, the tracks carry their cue identity.
        For the clip-based heuristic, `whole` fixes the cue decision across the replay (#44)."""
        if self.track_cue:
            cue = (
                self.cue_tracks(float("inf") if whole is None else whole)
                if cue_tracks is None
                else cue_tracks
            )
            paths, _ = self._paths(start, end)
            return [p for p in paths if p.track not in cue] + [
                replace(p, cue=True) for p in paths if p.track in cue
            ]
        paths, on_table = self._paths(start, end)
        if whole is None or whole <= end:
            return mark_cue_ball(paths, on_table)
        cached = self._cue
        if cached is not None and cached[0] == (start, whole):
            cue = cached[1]
        else:  # once per replay: the same for all its pictures
            cue = {p.track for p in mark_cue_ball(*self._paths(start, whole)) if p.cue}
            self._cue = ((start, whole), cue)
        others = [p for p in paths if p.track not in cue]
        return others + [replace(p, cue=True) for p in paths if p.track in cue]

    def _paths(self, start: float, end: float) -> tuple[list[Path], float]:
        """The trails from `start` to `end` and how white the whitest ball on the table was."""
        with self._lock:
            width = self.ball_width
            parts = []
            for track in self._tracks:
                first, after = bisect.bisect_left(track.times, start), bisect.bisect_right(track.times, end)
                if after - first >= 2:
                    times = track.times[first:after]
                    parts.append((np.array(track.points[first:after]), times, track.whiteness, track.number))
        paths = []
        for points, times, white, track in parts:
            if (rolled := _roll_point(points, MOVED * width)) is not None:
                paths.append(Path(points, times[0], times[-1], white, track=track, rolled=times[rolled]))
        return paths, max((white for _, _, white, _ in parts), default=0.0)

    def draw(self, frame: Frame, paths: list[Path]) -> Frame:
        """A copy of `frame` with `paths` drawn over it."""
        if not paths:
            return frame
        w = frame.shape[1]
        thickness = max(2, round(self.ball_width * THICKNESS * w))
        lines = frame.copy()
        for path in paths:
            points = np.round(path.points * w * (1 << SUBPIXEL)).astype(np.int32)
            colour = CUE_COLOUR if path.cue else OTHER_COLOUR
            cv2.polylines(lines, [points], False, colour, thickness, cv2.LINE_AA, SUBPIXEL)
        return cv2.addWeighted(lines, OPACITY, frame, 1 - OPACITY, 0)


def mark_cue_ball(paths: list[Path], on_table: float = 0.0) -> list[Path]:
    """`paths` with the cue ball's marked and put last. Of the balls white enough and about as white as the
    whitest ball on the table (`on_table`, still balls included), the cue ball is the one that rolled first:
    it is hit before the balls it hits (a pale ball can look as white as the cue ball under a bright lamp).
    Any other about as white that never was on the table at the same time as it is the cue ball too (the
    same ball, lost for a moment)."""
    white = [p for p in paths if p.whiteness >= max(WHITE_LEAST, on_table - WHITE_MARGIN)]
    if not white:
        return paths
    first = min(white, key=lambda p: (p.rolled, -p.whiteness))
    cue = [first]
    for path in sorted(white, key=lambda p: -p.whiteness):
        if path is first or path.whiteness < first.whiteness - WHITE_MARGIN:
            continue
        if all(path.end < c.start or path.start > c.end for c in cue):
            cue.append(path)
    others = [p for p in paths if not any(p is c for c in cue)]
    return others + [replace(c, cue=True) for c in cue]
