"""One camera feed: reads a source on a background thread and keeps a live and a delayed frame.

It also keeps the last few seconds of frames (`history`), so shots can be played back from them. A watcher
can see every frame (`on_frame`) or sample the latest frame on its own thread (`on_latest_frame`).

Reading on its own thread means a slow screen redraw never makes us drop camera frames. If the camera
disappears (unplugged, extender glitch, phone app closed) the feed keeps retrying, so the app on the
table PC recovers by itself.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

import cv2
from delay_buffer import DelayBuffer
from frames import Frame, Transform, decode, encode
from history import FrameHistory
from sources import Clock, Source

log = logging.getLogger(__name__)

RATE_REPORT_SECONDS = 5.0


def _identity(frame: Frame) -> Frame:
    return frame


class Feed:
    def __init__(
        self,
        name: str,
        open_source: Callable[[], Source],
        delay: float,
        transform: Transform = _identity,
        jpeg_quality: int = 85,
        retry_seconds: float = 2.0,
        clock: Clock = time.monotonic,
        history: float = 0.0,
        on_frame: Callable[[float, Frame], None] | None = None,
        *,
        on_latest_frame: Callable[[float, Frame], None] | None = None,
    ):
        self.name = name
        self.delay = delay
        self._open_source = open_source
        self._transform = transform
        self._quality = jpeg_quality
        self._retry = retry_seconds
        self._clock = clock
        self._buffer = DelayBuffer(delay)
        self._history: FrameHistory[Frame | bytes] | None = FrameHistory(history) if history > 0 else None
        self._on_frame = on_frame
        self._on_latest_frame = on_latest_frame
        self._watcher_failed = False
        self._lock = threading.Lock()
        self._frame_ready = threading.Condition(self._lock)
        self._pending_frame: tuple[float, Frame] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._watcher_thread: threading.Thread | None = None
        self._live: Frame | None = None
        self._disconnected_at: float | None = None
        self._cache: tuple[object, Frame] | None = None  # last decoded delayed frame
        self._count_start: float | None = None  # for reporting the real frame rate once per connection
        self._count = 0
        self.error: str | None = None

    @property
    def connected(self) -> bool:
        return self._live is not None

    def start(self) -> None:
        if self._on_latest_frame is not None:
            self._watcher_thread = threading.Thread(
                target=self._watch_latest,
                args=(self._on_latest_frame,),
                name=f"watch-{self.name}",
                daemon=True,
            )
            self._watcher_thread.start()
        self._thread = threading.Thread(target=self._run, name=f"feed-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._frame_ready:
            self._stop.set()
            self._pending_frame = None
            self._frame_ready.notify()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._watcher_thread is not None:
            self._watcher_thread.join(timeout=5)

    def live(self) -> Frame | None:
        """The newest frame, or None while the source is not delivering."""
        return self._live

    def delayed(self, now: float) -> Frame | None:
        """The frame from `delay` seconds ago, or None while still buffering."""
        with self._lock:
            item = self._buffer.delayed(now)
        if item is None:
            return None
        if self._cache is None or self._cache[0] is not item:
            self._cache = (item, decode(item))
        return self._cache[1]

    def live_item(self) -> Frame | bytes | None:
        """The newest frame as stored in the buffer (JPEG bytes unless `jpeg_quality` is 0), or None while
        the source is not delivering. The same object comes back until a new frame arrives."""
        if self._live is None:
            return None
        with self._lock:
            return self._buffer.newest()

    def delayed_item(self, now: float) -> Frame | bytes | None:
        """Like `delayed`, but the frame as stored in the buffer, without decoding it."""
        with self._lock:
            return self._buffer.delayed(now)

    def item_at(self, t: float) -> Frame | bytes | None:
        """The frame (as stored, see `live_item`) that was the newest at time `t` on the feed's clock, or None
        when it is no longer kept (see `history`) or the camera is not delivering."""
        if self._history is None or self._live is None:
            return None
        with self._lock:
            return self._history.at(t)

    def buffered_seconds(self, now: float) -> float:
        with self._lock:
            return self._buffer.buffered_seconds(now)

    def clip_frames(self, start: float, end: float) -> list[tuple[float, Frame | bytes]]:
        """Snapshot buffered frames before the feed can discard them."""
        with self._lock:
            disconnected = self._disconnected_at
            if self._history is None or (disconnected is not None and start >= disconnected):
                return []
            return self._history.between(start, end)

    def add_frame(self, frame: Frame) -> None:
        """Timestamp a newly read frame before transforming and storing it."""
        captured_at = self._clock()
        capture_shape = frame.shape[:2]
        frame = self._transform(frame)
        if not frame.size:
            raise ValueError("the crop is outside the camera image")
        item = encode(frame, self._quality)
        with self._lock:
            self._buffer.push(captured_at, item)
            if self._history is not None:
                self._history.push(captured_at, item)
            self._live = frame
            self._disconnected_at = None
        self._report_rate(capture_shape, frame.shape[:2], captured_at)
        if self._on_frame is not None:
            self._watcher_failed = self._notify(self._on_frame, captured_at, frame, self._watcher_failed)
        if self._on_latest_frame is not None:
            with self._frame_ready:
                if not self._stop.is_set():
                    self._pending_frame = captured_at, frame
                    self._frame_ready.notify()

    def _watch_latest(self, watcher: Callable[[float, Frame], None]) -> None:
        failed = False
        while True:
            with self._frame_ready:
                self._frame_ready.wait_for(lambda: self._pending_frame is not None or self._stop.is_set())
                if self._pending_frame is None:
                    return
                timestamp, frame = self._pending_frame
                self._pending_frame = None
            failed = self._notify(watcher, timestamp, frame, failed)

    def _notify(self, watcher: Callable[[float, Frame], None], t: float, frame: Frame, failed: bool) -> bool:
        try:
            watcher(t, frame)
        except Exception:  # a bug in a watcher must not stop the camera; log it once, not every frame
            if not failed:
                log.exception("%s: frame watcher failed", self.name)
            return True
        return False

    def _report_rate(self, capture_shape: tuple[int, int], output_shape: tuple[int, int], now: float) -> None:
        """Log the capture size, delivered frame rate and any change in output size once per connection.

        Cameras quietly fall back to other modes (the table camera gives 9 fps if asked for 720p at 30),
        so this is the first thing to check when the replay looks choppy.
        """
        if self._count_start is None:
            self._count_start, self._count = now, 0
            return
        if self._count < 0:
            return  # already reported
        self._count += 1
        elapsed = now - self._count_start
        if elapsed >= RATE_REPORT_SECONDS:
            height, width = capture_shape
            output_height, output_width = output_shape
            output = f" (output {output_width}x{output_height})" if output_shape != capture_shape else ""
            log.info("%s: %dx%d at %.1f fps%s", self.name, width, height, self._count / elapsed, output)
            self._count = -1

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                source = self._open_source()
            except (OSError, cv2.error) as e:
                self._lost(f"{self.name}: {e}")
                self._stop.wait(self._retry)
                continue
            with self._lock:
                self._buffer.clear()  # don't replay frames from before the gap
                if self._history is not None:
                    self._history.clear()
            self._count_start = None
            try:
                while not self._stop.is_set():
                    try:
                        frame = source.read()
                    except (OSError, cv2.error) as e:
                        self._lost(f"{self.name}: reading frames failed: {e}")
                        break
                    if frame is None:
                        self._lost(f"{self.name}: no frames")
                        break
                    try:
                        self.add_frame(frame)
                    except (ValueError, cv2.error) as error:
                        self._lost(f"{self.name}: processing frames failed: {error}")
                        break
                    if self.error is not None:
                        log.info("%s: connected", self.name)
                        self.error = None
            finally:
                try:
                    source.close()
                except (OSError, cv2.error):
                    log.exception("%s: closing source failed", self.name)
            self._stop.wait(self._retry)

    def _lost(self, message: str) -> None:
        with self._lock:
            self._pending_frame = None
            if self._live is not None:
                self._disconnected_at = self._clock()
                self._live = None
        if message != self.error:
            log.warning("%s", message)
        self.error = message
