"""Persistent shot replays using the same timed JPEG frames as the table screen."""

from __future__ import annotations

import bisect
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import chain
from operator import itemgetter
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from frames import Frame, as_jpeg, decode
from trails import Trails

if TYPE_CHECKING:
    from shot_replay import Clip

log = logging.getLogger(__name__)
ARCHIVE_NAME = "shot-replays.sqlite3"
REPLAY_LIMIT = 100
CAMERA_FEEDS = ("table", "stroke")


class MissingReplay(LookupError):
    """A selected shot is no longer in the archive."""


class ReplayFeed(Protocol):
    name: str

    def clip_frames(self, start: float, end: float) -> list[tuple[float, Frame | bytes]]: ...


@dataclass(frozen=True)
class SavedReplay:
    id: int
    duration: float
    frames: dict[str, list[tuple[float, bytes]]]

    def frame(self, feed: str, position: float) -> bytes | None:
        frames = self.frames.get(feed)
        if not frames:
            return None
        after = bisect.bisect_right(frames, position, key=itemgetter(0))
        return frames[max(0, after - 1)][1]


class ReplayVideo:
    """Walk the archived camera frames in playback order, keeping one frame of lookahead."""

    def __init__(self, duration: float, rows: dict[str, Iterator[sqlite3.Row]]):
        self.duration = duration
        self._rows = rows
        self._current = {feed: next(items, None) for feed, items in rows.items()}
        self.samples = {feed: row["jpeg"] for feed, row in self._current.items() if row is not None}
        self._next = {feed: next(rows[feed], None) for feed in self.samples}

    def frame(self, feed: str, position: float) -> bytes | None:
        following = self._next.get(feed)
        while following is not None and following["position"] <= position:
            self._current[feed] = following
            following = next(self._rows[feed], None)
        self._next[feed] = following
        current = self._current.get(feed)
        return current["jpeg"] if current is not None else None


@dataclass(frozen=True)
class ReplaySnapshot:
    frames: dict[str, list[tuple[float, Frame | bytes]]]
    trails: Trails | None


class ReplayArchive:
    def __init__(
        self,
        path: Path,
        feeds: tuple[ReplayFeed, ...],
        *,
        trails: Trails | None = None,
        jpeg_quality: int = 85,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.path = path
        self._feeds = feeds
        self._trails = trails
        self._quality = jpeg_quality
        self._clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS replays (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at REAL NOT NULL,
                    duration REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frames (
                    replay INTEGER NOT NULL REFERENCES replays(id) ON DELETE CASCADE,
                    feed TEXT NOT NULL,
                    position REAL NOT NULL,
                    jpeg BLOB NOT NULL,
                    PRIMARY KEY (replay, feed, position)
                ) WITHOUT ROWID;
            """)
            with db:
                db.execute("BEGIN IMMEDIATE")
                columns = {row["name"] for row in db.execute("PRAGMA table_info(replays)")}
                if "replay_key" not in columns:
                    db.execute("ALTER TABLE replays ADD COLUMN replay_key TEXT")
                if "is_break" not in columns:
                    db.execute("ALTER TABLE replays ADD COLUMN is_break INTEGER NOT NULL DEFAULT 0")
                if "starting_balls" not in columns:
                    db.execute("ALTER TABLE replays ADD COLUMN starting_balls INTEGER")
                if "break_start" not in columns:
                    db.execute("ALTER TABLE replays ADD COLUMN break_start INTEGER NOT NULL DEFAULT 0")
                    if "is_break" in columns:
                        db.execute("""
                            WITH detections AS (
                                SELECT id, is_break, LAG(is_break, 1, 0) OVER (ORDER BY id) AS previous
                                FROM replays
                            )
                            UPDATE replays SET break_start = 1
                            WHERE id IN (SELECT id FROM detections WHERE is_break AND NOT previous)
                        """)
                db.execute("CREATE INDEX IF NOT EXISTS replay_keys ON replays (replay_key)")
        self._latest_saved: tuple[Clip, int] | None = None
        self._stopping = threading.Event()
        self._capture = ThreadPoolExecutor(max_workers=1, thread_name_prefix="replay-capture")
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="replay-archive")

    @contextmanager
    def _connect(self, *, check_same_thread: bool = True) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, check_same_thread=check_same_thread)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def record(self, clip: Clip, now: float) -> None:
        """Capture at the end of post-roll, independently of encoding and SQLite writes."""
        recorded_at = time.time()
        snapshot = (
            self._snapshot(clip) if clip.end <= now else self._capture.submit(self._after_post_roll, clip)
        )
        self._writer.submit(self._save, clip, recorded_at, snapshot)

    def close(self) -> None:
        self._stopping.set()
        self._capture.shutdown()
        self._writer.shutdown()

    def _after_post_roll(self, clip: Clip) -> ReplaySnapshot:
        self._stopping.wait(max(0.0, clip.end - self._clock()))
        return self._snapshot(clip)

    def _snapshot(self, clip: Clip) -> ReplaySnapshot:
        frames = {feed.name: feed.clip_frames(clip.start, clip.end) for feed in self._feeds}
        trails = self._trails.snapshot(clip.start, clip.end) if self._trails is not None else None
        return ReplaySnapshot(frames, trails)

    def _save(
        self, clip: Clip, recorded_at: float, snapshot: ReplaySnapshot | Future[ReplaySnapshot]
    ) -> None:
        try:
            if isinstance(snapshot, Future):
                snapshot = snapshot.result()
            frames, trails = snapshot.frames, snapshot.trails
            if not frames.get("table"):
                log.warning("shot %d: no table frames available to save", clip.number)
                return

            cue = trails.cue_tracks(clip.end) if trails is not None else frozenset()
            jpeg_frames = []
            for name, items in frames.items():
                for t, item in items:
                    if name == "table" and trails is not None:
                        paths = trails.paths(clip.start, t, whole=clip.end, cue_tracks=cue)
                        if paths:
                            item = trails.draw(decode(item), paths)
                    jpeg_frames.append((name, t - clip.start, as_jpeg(item, self._quality)))

            with self._connect() as db, db:
                # Keep the raw detection so a suppressed clip also blocks the next candidate in its run.
                replay = db.execute(
                    """INSERT INTO replays (recorded_at, duration, replay_key, is_break, break_start,
                                            starting_balls)
                       VALUES (?, ?, ?, ?, ? AND NOT COALESCE(
                           (SELECT is_break FROM replays ORDER BY id DESC LIMIT 1), 0
                       ), ?)""",
                    (recorded_at, clip.duration, clip.key, clip.is_break, clip.is_break, clip.starting_balls),
                ).lastrowid
                db.executemany(
                    "INSERT INTO frames (replay, feed, position, jpeg) VALUES (?, ?, ?, ?)",
                    ((replay, *frame) for frame in jpeg_frames),
                )
                db.execute(
                    """DELETE FROM replays WHERE id <= (
                        SELECT id FROM replays ORDER BY id DESC LIMIT 1 OFFSET ?
                    )""",
                    (REPLAY_LIMIT,),
                )
            self._latest_saved = (clip, replay)
        except Exception:
            log.exception("shot %d: could not save replay", clip.number)

    def list(self) -> list[dict]:
        with self._connect() as db:
            return [
                dict(row, is_break=bool(row["is_break"]), is_last_shot=bool(row["is_last_shot"]))
                for row in db.execute(
                    """WITH breaks AS (
                           SELECT id, LAG(id, 1, 0) OVER (ORDER BY id) AS previous_break
                           FROM replays WHERE break_start
                       ), last_shots AS (
                           SELECT MAX(shot.id) AS id
                           FROM breaks JOIN replays AS shot
                               ON shot.id > breaks.previous_break AND shot.id < breaks.id
                           WHERE NOT shot.is_break AND shot.starting_balls BETWEEN 2 AND 3
                           GROUP BY breaks.id
                       )
                       SELECT id, recorded_at, duration, break_start AS is_break,
                              id IN (SELECT id FROM last_shots) AS is_last_shot
                       FROM replays ORDER BY id DESC"""
                )
            ]

    def load_last(self, clip: Clip | None) -> SavedReplay | None:
        """Load the exact in-process clip, or the latest saved one after a restart."""
        if clip is None:
            return self.load(None)
        saved = self._latest_saved
        return self.load(saved[1]) if saved is not None and saved[0] is clip else None

    def load(self, replay_id: int | None) -> SavedReplay | None:
        with self._connect() as db:
            return self._load(db, replay_id)

    @contextmanager
    def video_source(self, replay_id: int) -> Iterator[ReplayVideo]:
        # A single streaming response reads this snapshot sequentially, possibly on different workers.
        with self._connect(check_same_thread=False) as db:
            db.execute("BEGIN")
            replay = db.execute("SELECT duration FROM replays WHERE id = ?", (replay_id,)).fetchone()
            if replay is None:
                raise MissingReplay(replay_id)
            rows = {
                feed: db.execute(
                    "SELECT position, jpeg FROM frames WHERE replay = ? AND feed = ? ORDER BY position",
                    (replay_id, feed),
                )
                for feed in CAMERA_FEEDS
            }
            video = ReplayVideo(replay["duration"], rows)
            if not video.samples:
                raise MissingReplay(replay_id)
            yield video

    @contextmanager
    def selection(self, replay_ids: list[int]) -> Iterator[tuple[dict[str, bytes], Iterator[SavedReplay]]]:
        """Read selected shots one at a time from the same snapshot, even during archive rotation."""
        ordered_ids = sorted(replay_ids)
        # The export's frame preparation worker consumes the snapshot after validation.
        with self._connect(check_same_thread=False) as db:
            db.execute("BEGIN")
            samples = {}
            for replay_id in ordered_ids:
                if db.execute("SELECT 1 FROM replays WHERE id = ?", (replay_id,)).fetchone() is None:
                    raise MissingReplay(replay_id)
                for feed in CAMERA_FEEDS:
                    if feed in samples:
                        continue
                    row = db.execute(
                        "SELECT jpeg FROM frames WHERE replay = ? AND feed = ? ORDER BY position LIMIT 1",
                        (replay_id, feed),
                    ).fetchone()
                    if row is not None:
                        samples[feed] = row["jpeg"]

            def replays() -> Iterator[SavedReplay]:
                for replay_id in ordered_ids:
                    replay = self._load(db, replay_id)
                    if replay is None:
                        raise MissingReplay(replay_id)
                    yield replay

            yield samples, replays()

    @staticmethod
    def _load(db: sqlite3.Connection, replay_id: int | None) -> SavedReplay | None:
        rows = db.execute(
            """SELECT replays.id, duration, feed, position, jpeg
               FROM replays JOIN frames ON replays.id = frames.replay
               WHERE replays.id = COALESCE(?, (SELECT MAX(id) FROM replays))
               ORDER BY feed, position""",
            (replay_id,),
        )
        first = rows.fetchone()
        if first is None:
            return None
        frames: dict[str, list[tuple[float, bytes]]] = {}
        for row in chain((first,), rows):
            frames.setdefault(row["feed"], []).append((row["position"], row["jpeg"]))
        return SavedReplay(first["id"], first["duration"], frames)

    def load_key(self, key: str) -> SavedReplay | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT id FROM replays WHERE replay_key = ? ORDER BY id DESC LIMIT 1", (key,)
            ).fetchone()
        return None if row is None else self.load(row["id"])
