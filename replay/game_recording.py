"""Record the live table independently of automatic shot detection."""

from __future__ import annotations

import errno
import logging
import re
import threading
import time
from collections import deque
from fractions import Fraction
from pathlib import Path
from shutil import disk_usage

import av
import cv2
from frames import Frame

log = logging.getLogger(__name__)
CAMERA_TIMEOUT = 2.0
CAMERA_LOST = "The table camera stopped delivering frames."
MAX_PENDING_FRAMES = 16
MIN_FREE_BYTES = 1024**3  # Leave room for scores and saved replays on the same volume.
FINALIZE_HEADROOM_BYTES = 64 * 1024**2  # Allow for buffered video packets and MP4 finalization.
LOW_DISK_SPACE = "Free up disk space to record games."
DISK_SPACE_INTERRUPTED = "Game recording stopped because disk space is low."
TIME_BASE = Fraction(1, 1000)
RECORDING_NAME = re.compile(r"game-(\d{19})(-partial)?\.mp4")


class GameRecorder:
    def __init__(self, directory: Path):
        self.directory = directory
        self._changed = threading.Condition()
        self._frames: deque[tuple[float, Frame]] = deque()
        self._thread: threading.Thread | None = None
        self._id: str | None = None
        self._saving = False
        self._show_replay_trails = True
        self._error: str | None = None
        self._last_frame = 0.0
        self._camera = "pool"

    @property
    def camera(self) -> str:
        return self._camera

    def start(self, *, show_replay_trails: bool = True, camera: str = "pool") -> bool:
        with self._changed:
            if self._thread is not None:
                return False
            self.directory.mkdir(parents=True, exist_ok=True)
            if not self._has_disk_space():
                raise OSError(errno.ENOSPC, LOW_DISK_SPACE)
            self._id = str(time.time_ns())
            self._saving = False
            self._show_replay_trails = show_replay_trails
            self._camera = camera
            self._error = None
            self._last_frame = time.monotonic()
            self._thread = threading.Thread(target=self._write, args=(self._id,), name="game-recorder")
            self._thread.start()
            return True

    def stop(self, recording_id: str, *, camera_connected: bool) -> bool:
        with self._changed:
            if recording_id != self._id:
                return False
            if not self._saving:
                if not camera_connected:
                    self._finish(CAMERA_LOST)
                elif not self._finish_if_camera_lost(time.monotonic()):
                    self._finish()
            return True

    def close(self) -> None:
        with self._changed:
            thread = self._thread
            if thread is not None and not self._saving:
                self._finish("The app stopped during the game recording.")
        if thread is not None:
            thread.join()

    def add_frame(self, timestamp: float, frame: Frame, *, camera: str = "pool") -> None:
        with self._changed:
            if self._id is None or self._saving or camera != self._camera or timestamp < self._last_frame:
                return
            if self._finish_if_camera_lost(timestamp):
                return
            if len(self._frames) >= MAX_PENDING_FRAMES:
                self._finish("The encoder could not keep up with the table camera.")
                return
            self._frames.append((timestamp, frame))
            self._last_frame = timestamp
            self._changed.notify()

    def status(self) -> dict:
        with self._changed:
            return {
                "active": self._id,
                "saving": self._saving,
                "error": self._error,
                "show_replay_trails": self._show_replay_trails,
            }

    def hides_replay_trails(self, camera: str = "pool") -> bool:
        with self._changed:
            return (
                self._id is not None
                and not self._saving
                and camera == self._camera
                and not self._show_replay_trails
            )

    def recordings(self) -> list[dict]:
        files = []
        for path in sorted(self.directory.glob("game-*.mp4"), reverse=True):
            if match := RECORDING_NAME.fullmatch(path.name):
                files.append(
                    {
                        "name": path.name,
                        "started_at": int(match[1]) / 1e9,
                        "partial": match[2] is not None,
                    }
                )
        return files

    def download(self, name: str) -> Path | None:
        path = self.directory / name
        return path if RECORDING_NAME.fullmatch(name) and path.is_file() else None

    def _has_disk_space(self) -> bool:
        return disk_usage(self.directory).free >= MIN_FREE_BYTES + FINALIZE_HEADROOM_BYTES

    def _finish(self, error: str | None = None) -> None:
        self._saving = True
        if error is not None:
            self._error = error
            log.warning("Game recording interrupted: %s", error)
        self._changed.notify()

    def _finish_if_camera_lost(self, now: float) -> bool:
        if now - self._last_frame < CAMERA_TIMEOUT:
            return False
        self._finish(CAMERA_LOST)
        return True

    def _next_frame(self) -> tuple[float, Frame] | None:
        with self._changed:
            # Use capture time so the encoder cannot hide a camera outage by draining a backlog.
            timeout = max(0.0, self._last_frame + CAMERA_TIMEOUT - time.monotonic())
            if not self._changed.wait_for(lambda: self._frames or self._saving, timeout):
                self._finish(CAMERA_LOST)
            return self._frames.popleft() if self._frames else None

    def _write(self, recording_id: str) -> None:
        path = self.directory / f"game-{recording_id}.part"
        try:
            first = self._next_frame()
            if first is None:
                with self._changed:
                    self._error = self._error or "The recording ended before the first camera frame."
                return
            if not self._has_disk_space():
                with self._changed:
                    self._finish(DISK_SPACE_INTERRUPTED)
                return
            self._encode(path, first)
            suffix = "-partial.mp4" if self._error else ".mp4"
            path.rename(self.directory / f"game-{recording_id}{suffix}")
        except Exception:
            log.exception("Could not save game recording")
            with self._changed:
                self._error = "Could not save the game recording. Check the app log and available disk space."
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not remove the unfinished game recording", exc_info=True)
            with self._changed:
                self._frames.clear()
                self._thread = None
                self._id = None
                self._saving = False

    def _encode(self, path: Path, first: tuple[float, Frame]) -> None:
        start, image = first
        height, width = image.shape[:2]
        scale = min(1.0, 1280 / width, 720 / height)
        size = (max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2))
        with av.open(str(path), "w", format="mp4", options={"movflags": "+faststart"}) as output:
            video = output.add_stream("libx264", rate=30, options={"preset": "ultrafast", "crf": "20"})
            video.width, video.height = size
            video.pix_fmt = "yuv420p"
            video.codec_context.time_base = TIME_BASE
            video.codec_context.thread_count = 2
            pts = -1
            item: tuple[float, Frame] | None = first
            while item is not None:
                timestamp, image = item
                if image.shape[:2] != size[::-1]:
                    image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
                frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                pts = max(pts + 1, round((timestamp - start) / TIME_BASE))
                frame.pts = pts
                frame.time_base = TIME_BASE
                output.mux(video.encode(frame))
                if not self._has_disk_space():
                    with self._changed:
                        self._finish(DISK_SPACE_INTERRUPTED)
                    break
                item = self._next_frame()
            output.mux(video.encode())
