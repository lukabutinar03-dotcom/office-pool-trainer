"""Automatic replay of every shot: turns detected shots into clips and keeps time while one plays.

The table feed calls `on_frame` for each frame it sends to the detector. When the detector reports the end of
a shot, its clip starts playing at once, at normal speed: from `before` seconds before the first ball moved
to `after` seconds after the last one stopped, at most `longest` seconds (the start with the hit is kept,
the end is cut off). A shot found while another replay is playing does not cut it off (#39): it is nearly
always a ball still settling or a false shot. It is not replayed by itself, but it is the last shot, so
*Replay last shot* plays it. The web app asks `frame_time` which moment of the buffered camera pictures to
show, so the table and stroke pictures stay in step, and `status` tells the screen what is playing.
`with_trails` draws the balls' trails on the table pictures of the replay (see trails.py).
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from statistics import median

from frames import Frame, decode
from history import FrameHistory
from pocket_events import PocketEvent
from replay_archive import SavedReplay
from shots import MAX_FRAME_GAP, Balls, Shot, ShotDetector
from table_area import TableArea
from trails import LOST, Trails

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClipSettings:
    """Which part of a shot is replayed. Command-line options in `options.py`."""

    before: float = 1.0  # seconds shown before the first ball moved
    after: float = 0.5  # seconds shown after the last ball stopped
    longest: float = 8.0  # the longest clip, in seconds


@dataclass(frozen=True)
class Clip:
    """A replay: shot number `number`, from `start` to `end` on the feed's clock."""

    number: int
    start: float
    end: float
    key: str | None = field(default=None, compare=False)
    is_break: bool = False
    starting_balls: int | None = None
    pocket_events: tuple[PocketEvent, ...] = ()

    @property
    def duration(self) -> float:
        return self.end - self.start


def clip_for(shot: Shot, number: int, settings: ClipSettings, oldest: float | None = None) -> Clip:
    """The clip for a shot. It starts no earlier than `oldest`, the oldest moment still in memory."""
    start = shot.start - settings.before
    if oldest is not None:
        start = max(start, oldest)
    return Clip(
        number,
        start,
        min(shot.end + settings.after, start + settings.longest),
        is_break=shot.is_break,
        starting_balls=shot.starting_balls,
    )


@dataclass(frozen=True)
class Playback:
    clip: Clip
    started: float  # when playing started, on the same clock
    cue_tracks: frozenset[int] = frozenset()
    saved: SavedReplay | None = None

    def position(self, now: float) -> float:
        """Seconds into the clip, held at the end once it has played."""
        return min(max(0.0, now - self.started), self.clip.duration)

    def playing(self, now: float) -> bool:
        return now - self.started < self.clip.duration


@dataclass(frozen=True)
class TableObservation:
    time: float
    frame: Frame
    balls: Balls
    table: TableArea | None
    cue: int | None


class ShotReplay:
    """Detects shots on the table feed and plays each one back once."""

    def __init__(
        self,
        detector: ShotDetector | None = None,
        clip: ClipSettings | None = None,
        clock: Callable[[], float] = time.monotonic,
        history: float | None = None,
        trails: bool = True,
        *,
        background_detection: bool = False,
    ):
        self.detector = detector or ShotDetector()
        self.clip_settings = clip or ClipSettings()
        settings = self.detector.settings
        self._ball_counts = FrameHistory[int](
            self.clip_settings.before + settings.longest + settings.still + MAX_FRAME_GAP
        )
        self._pocket_views = FrameHistory[frozenset[int] | None](self._ball_counts.seconds)
        self._pocket_table: TableArea | None = None
        self._clock = clock
        self._background_detection = background_detection
        self._history = history  # seconds of pictures the feeds keep, None for no limit
        self._tracks = Trails(
            keep=history if trails else max(2 * LOST, self._pocket_views.seconds), track_cue=True
        )
        self.trails = self._tracks if trails else None
        self._observation: TableObservation | None = None
        self._tracking_failed = False
        self._lock = threading.Lock()
        self._shots = 0
        self._last: Clip | None = None
        self._playback: Playback | None = None
        self._listeners: list[Callable[[Shot, float], None]] = []
        self._clip_listeners: list[Callable[[Clip, float], None]] = []
        self._buffer_has_frame: Callable[[float], bool] | None = None
        self._load_last: Callable[[Clip | None], SavedReplay | None] | None = None
        self._load_key: Callable[[str], SavedReplay | None] | None = None

    def replay_sources(
        self,
        buffer_has_frame: Callable[[float], bool],
        load_last: Callable[[Clip | None], SavedReplay | None] | None,
        load_key: Callable[[str], SavedReplay | None] | None = None,
    ) -> None:
        """Connect the manual replay command to the table feed and optional archive."""
        self._buffer_has_frame = buffer_has_frame
        self._load_last = load_last
        self._load_key = load_key

    def add_listener(self, listener: Callable[[Shot, float], None]) -> None:
        """Call `listener(shot, now)` whenever a shot ends (the game's turns, see games.py). Both are on this
        replay's clock."""
        self._listeners.append(listener)

    def add_clip_listener(self, listener: Callable[[Clip, float], None]) -> None:
        """Call a listener for each new clip, including those that do not play automatically."""
        self._clip_listeners.append(listener)

    def on_frame(self, t: float, frame: Frame) -> None:
        """Called by the table feed with the frame and its capture time."""
        shot = self.detector.update(t, frame)
        balls = self.detector.found
        table = self.detector.table.area
        pocket_view = balls.blocked_pockets
        cue = None
        try:
            cue = self._tracks.add(t, balls)
        except Exception:  # tracking identities must not stop shot detection
            pocket_view = None
            if not self._tracking_failed:
                log.exception("ball tracks failed")
            self._tracking_failed = True
        with self._lock:
            self._ball_counts.push(t, len(balls) - len(balls.near_occlusion | balls.in_pocket_zone))
            if table is not self._pocket_table:
                self._pocket_views.clear()
                self._pocket_table = table
            if table is not None and table.pockets:
                self._pocket_views.push(t, pocket_view)
        self._observation = TableObservation(t, frame, balls, table, cue)
        if shot is not None:
            # Start playback when the background result is ready so it shows the whole pre-roll.
            self.add(shot, self._clock() if self._background_detection else t)

    def _playback_for(self, clip: Clip, now: float) -> Playback:
        cue_tracks = self.trails.cue_tracks(clip.end) if self.trails is not None else frozenset()
        return Playback(clip, now, cue_tracks)

    def table_observation(self, frame: Frame, now: float) -> TableObservation | None:
        """Return frame, detections and identity together, even if the feed is a frame ahead."""
        observation = self._observation
        if observation is not None and (
            observation.frame is frame
            or (observation.frame.shape == frame.shape and 0 <= now - observation.time < MAX_FRAME_GAP)
        ):
            return observation
        return None

    def _starting_ball_count(self, clip: Clip, shot_start: float) -> int | None:
        """Sample near the start of the pre-roll the clip actually shows."""
        end = min(clip.end, shot_start)
        if end <= clip.start:
            return None
        counts = [(t, count) for t, count in self._ball_counts.between(clip.start, end) if t < shot_start]
        if not counts:
            return None
        samples = [
            next(
                (count for t, count in counts if t >= clip.start + (end - clip.start) * fraction),
                counts[-1][1],
            )
            for fraction in (0.10, 0.25, 0.40)
        ]
        return int(median(samples))

    def add(self, shot: Shot, now: float) -> Clip:
        """A shot has ended: play it from `now`, unless another replay is still playing (see the module)."""
        with self._lock:
            self._shots += 1
            # A very long shot can start before the oldest picture in memory: start a second after that.
            oldest = None if self._history is None else now - self._history + 1.0
            clip = replace(clip_for(shot, self._shots, self.clip_settings, oldest), key=uuid.uuid4().hex)
            replayable = not self._background_detection or self._buffer_can_replay(clip, now)
            if not replayable and clip.start < shot.start < clip.end:
                # The camera may have started during pre-roll. Try starting at the shot itself.
                clip = replace(clip, start=shot.start)
                replayable = self._buffer_can_replay(clip, now)
            if replayable and clip.starting_balls is None:
                clip = replace(clip, starting_balls=self._starting_ball_count(clip, shot.start))
            if replayable and self._pocket_table is not None and self._pocket_views:
                try:
                    width, _ = self._pocket_table.size
                    pockets = [(x / width, y / width, r / width) for x, y, r in self._pocket_table.pockets]
                    views = self._pocket_views.between(shot.start - 1, now)
                    events = self._tracks.pocket_events(pockets, views, shot.start, clip.end)
                    clip = replace(
                        clip, pocket_events=tuple(event for event in events if event.time >= clip.start)
                    )
                except Exception:
                    log.exception("shot %d: pocket observations failed", clip.number)
            self._last = clip
            playing = self._playback if self._playback is not None and self._playback.playing(now) else None
            if replayable and playing is None:
                self._playback = self._playback_for(clip, now)
        if not replayable:
            log.info("shot %d: footage is no longer available for replay", clip.number)
        elif playing is None:
            log.info(
                "shot %d: balls moved for %.1f s, replaying %.1f s", clip.number, shot.duration, clip.duration
            )
        else:
            log.info(
                "shot %d: balls moved for %.1f s, not replayed: shot %d's replay is playing",
                clip.number,
                shot.duration,
                playing.clip.number,
            )
        for listener in self._listeners:
            try:
                listener(replace(shot, replay_key=clip.key), now)
            except Exception:
                log.exception("shot %d: a listener failed", clip.number)  # the replay goes on regardless
        if not replayable:
            return clip
        for listener in self._clip_listeners:
            try:
                listener(clip, now)
            except Exception:
                log.exception("shot %d: a clip listener failed", clip.number)
        return clip

    def play_saved(self, replay: SavedReplay) -> None:
        with self._lock:
            self._playback = Playback(Clip(replay.id, 0.0, replay.duration), self._clock(), saved=replay)

    def saved_frame(self, feed: str, now: float) -> bytes | None:
        playback = self._playback
        if playback is None or playback.saved is None or not playback.playing(now):
            return None
        return playback.saved.frame(feed, playback.position(now))

    def replay_last(self) -> bool:
        """Replay the last shot from the buffer or the corresponding saved clip."""
        with self._lock:
            clip, now = self._last, self._clock()
            if clip is not None and self._buffer_can_replay(clip, now):
                self._playback = self._playback_for(clip, now)
                return True
        saved = self._load_last(clip) if self._load_last is not None else None
        with self._lock:
            if saved is None or self._last is not clip:
                return False
            self._playback = Playback(Clip(saved.id, 0.0, saved.duration), self._clock(), saved=saved)
            return True

    def _buffer_can_replay(self, clip: Clip, now: float) -> bool:
        # The requested frame advances at the same rate as the history cutoff.
        in_history = self._history is None or now - clip.start < self._history
        return (
            clip.duration > 0
            and in_history
            and (self._buffer_has_frame is None or self._buffer_has_frame(clip.start))
        )

    def skip(self) -> bool:
        """Stop the replay that is playing. False when none is."""
        with self._lock:
            playing = self._playback is not None and self._playback.playing(self._clock())
            self._playback = None
            return playing

    def replay_by_key(self, key: str) -> bool:
        """Review the exact clip attached to a confirmed shot, while its footage is available."""
        with self._lock:
            clip, now = self._last, self._clock()
            if clip is not None and clip.key == key and self._buffer_can_replay(clip, now):
                self._playback = self._playback_for(clip, now)
                return True
        saved = self._load_key(key) if self._load_key is not None else None
        if saved is None:
            return False
        self.play_saved(saved)
        return True

    def frame_time(self, now: float) -> float | None:
        """The moment of the buffered pictures to show, or None outside an active buffered replay."""
        moment = self.moment(now)
        return None if moment is None else moment[1]

    def moment(self, now: float) -> tuple[float, float] | None:
        """The start of the clip being shown and the moment of it to show now, or None (see `frame_time`)."""
        playback = self._playback
        if playback is None or playback.saved is not None or not playback.playing(now):
            return None
        return playback.clip.start, playback.clip.start + playback.position(now)

    def with_trails(self, item: Frame | bytes, moment: tuple[float, float] | None) -> Frame | bytes:
        """A table picture of the replay (as the feed keeps it) from `moment` (see `moment`), with the trails
        of the balls that rolled since the clip started drawn over it. Unchanged when `moment` is None (the
        picture is not one of the replay), or before a ball rolls."""
        if moment is None or self.trails is None:
            return item
        playback = self._playback
        if playback is not None and playback.clip.start == moment[0]:
            paths = self.trails.paths(*moment, whole=playback.clip.end, cue_tracks=playback.cue_tracks)
        else:
            paths = self.trails.paths(*moment)
        return self.trails.draw(decode(item), paths) if paths else item

    def status(self, now: float) -> dict:
        """What the screen needs: the shots so far, the replay playing, and for tuning the balls found and
        moving right now."""
        playback = self._playback
        replay = None
        if playback is not None and playback.playing(now):
            replay = {
                "shot": playback.clip.number,
                "started_at": playback.started,
                "position": round(playback.position(now), 2),
                "duration": round(playback.clip.duration, 2),
            }
            if playback.saved is not None:
                replay["saved_feeds"] = list(playback.saved.frames)
            if playback.clip.pocket_events:
                shown_at = playback.clip.start + playback.position(now)
                replay["pocket_events"] = [
                    {"kind": event.kind, "pocket": event.pocket}
                    for event in playback.clip.pocket_events
                    if event.time <= shown_at
                ]
        return {
            "shots": self._shots,
            "moving": self.detector.moving,
            "balls": self.detector.balls,
            "moving_balls": self.detector.moving_balls,
            "replay": replay,
        }
