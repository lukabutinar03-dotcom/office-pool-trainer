"""Where frames come from: a USB camera, a phone stream, a video file or a generated test pattern.

Every source has `read()` (the next frame, or None when it has nothing) and `close()`. Video files and the
test pattern are paced to real time, so the replay behaves the same as with a real camera. That is what
lets us develop and test without the table camera.
"""

from __future__ import annotations

import logging
import math
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

Frame = np.ndarray
Clock = Callable[[], float]
Sleep = Callable[[float], None]

TEST_PATTERN = "test"
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CameraControls:
    """Fixed picture settings for a USB camera. None leaves that setting on the camera's automatic.

    `exposure` is in the backend's own unit: DirectShow and Media Foundation take log2 of seconds, so -6 is
    1/64 s and -7 is 1/128 s. `white_balance` is a colour temperature in kelvin, `gain` the backend's raw
    value.
    """

    exposure: float | None = None
    white_balance: int | None = None
    gain: float | None = None

    def __bool__(self) -> bool:
        return any(v is not None for v in (self.exposure, self.white_balance, self.gain))

    def apply(self, cap: cv2.VideoCapture, name: str, backend: int) -> None:
        """Set the controls on an open camera, then log what the camera reports for each."""
        if self.exposure is not None:
            exposure_mode = (cv2.CAP_PROP_AUTO_EXPOSURE, 1) if backend == cv2.CAP_V4L2 else None
            _set_control(
                cap, name, "exposure", cv2.CAP_PROP_EXPOSURE, self.exposure, manual_mode=exposure_mode
            )
        if self.white_balance is not None:
            temperature = cv2.CAP_PROP_TEMPERATURE if backend == cv2.CAP_MSMF else cv2.CAP_PROP_WB_TEMPERATURE
            white_balance_mode = (cv2.CAP_PROP_AUTO_WB, 0) if backend == cv2.CAP_V4L2 else None
            _set_control(
                cap, name, "white balance", temperature, self.white_balance, manual_mode=white_balance_mode
            )
        if self.gain is not None:
            _set_control(cap, name, "gain", cv2.CAP_PROP_GAIN, self.gain)


def _set_control(
    cap: cv2.VideoCapture,
    name: str,
    label: str,
    prop: int,
    value: float,
    *,
    manual_mode: tuple[int, int] | None = None,
) -> None:
    if manual_mode is None:
        _write_control(cap, name, label, prop, value)
        return

    mode_prop, manual = manual_mode
    try:
        previous = cap.get(mode_prop)
    except cv2.error as error:
        log.warning("camera %s: could not read %s mode: %s", name, label, error)
        return
    # V4L2 exposure modes are 0–3 and auto white balance is a boolean.
    valid_modes = (0, 1, 2, 3) if mode_prop == cv2.CAP_PROP_AUTO_EXPOSURE else (0, 1)
    if previous not in valid_modes:
        log.warning("camera %s: %s mode unavailable (camera reports %g)", name, label, previous)
        return
    changed = previous != manual
    if changed and not _write_control(cap, name, f"{label} mode", mode_prop, manual):
        return
    if not _write_control(cap, name, label, prop, value) and changed:
        _write_control(cap, name, f"{label} mode restore", mode_prop, previous)


def _write_control(cap: cv2.VideoCapture, name: str, label: str, prop: int, value: float) -> bool:
    try:
        accepted = bool(cap.set(prop, value))
    except cv2.error as error:
        log.warning("camera %s: %s %g failed: %s", name, label, value, error)
        return False
    try:
        reported = cap.get(prop)
    except cv2.error as error:
        log.warning("camera %s: %s %g accepted=%s, readback failed: %s", name, label, value, accepted, error)
        return accepted
    if accepted:
        log.info("camera %s: %s set to %g (camera reports %g)", name, label, value, reported)
    else:
        log.warning("camera %s: %s %g not accepted (camera reports %g)", name, label, value, reported)
    return accepted


class Source(Protocol):
    def read(self) -> Frame | None: ...

    def close(self) -> None: ...


class Pacer:
    """Waits between frames so they come out at `fps`, like a camera would deliver them."""

    def __init__(self, fps: float, clock: Clock = time.monotonic, sleep: Sleep = time.sleep):
        self.interval = 1.0 / fps
        self._clock = clock
        self._sleep = sleep
        self._due: float | None = None

    def wait(self) -> None:
        now = self._clock()
        if self._due is None or now - self._due > self.interval:
            # First frame, or we fell behind: restart the schedule instead of bursting to catch up.
            self._due = now
        elif self._due > now:
            self._sleep(self._due - now)
        self._due += self.interval


class CameraSource:
    """A live camera (device index) or a stream URL, for example a phone running an IP camera app."""

    def __init__(
        self,
        target: int | str,
        width: int,
        height: int,
        fps: int,
        *,
        preferred_backend: int = cv2.CAP_MSMF,
        controls: CameraControls | None = None,
    ):
        self._controls = controls or CameraControls()
        self._first_frame: Frame | None = None
        self._stream = isinstance(target, str)
        if isinstance(target, str):
            try:
                self._cap = self._open_capture(target, width, height, fps)
            except (OSError, cv2.error):
                raise OSError("cannot open camera stream") from None
            self.backend = cv2.CAP_ANY
            return
        if sys.platform != "win32":
            self._cap = self._open_capture(target, width, height, fps)
            self.backend = cv2.CAP_ANY
            if self._controls:
                backend = int(self._cap.get(cv2.CAP_PROP_BACKEND))
                self._controls.apply(self._cap, str(target), backend)
            return

        backends = ((cv2.CAP_MSMF, "Media Foundation"), (cv2.CAP_DSHOW, "DirectShow"))
        if preferred_backend == cv2.CAP_DSHOW:
            backends = backends[::-1]
        failures = []
        for backend, name in backends:
            try:
                cap = self._open_capture(target, width, height, fps, backend)
                try:
                    ok, frame = cap.read()
                    if not ok or frame is None or frame.size == 0:
                        raise OSError("opened, but no frames")
                except (OSError, cv2.error):
                    cap.release()
                    raise
            except (OSError, cv2.error) as error:
                failures.append(f"{name}: {error}")
                continue
            if failures:
                log.warning("camera %s: %s", target, "; ".join(failures))
            log.info("camera %s: receiving frames through %s", target, name)
            self._cap, self._first_frame = cap, frame
            self.backend = backend
            if self._controls:
                self._controls.apply(cap, f"{target} ({name})", backend)
            return
        raise OSError(f"camera {target}: {'; '.join(failures)}")

    @staticmethod
    def _open_capture(
        target: int | str, width: int, height: int, fps: int, backend: int = cv2.CAP_ANY
    ) -> cv2.VideoCapture:
        cap = cv2.VideoCapture(target, backend)
        try:
            if not cap.isOpened():
                raise OSError(f"cannot open camera {target!r}")
            if isinstance(target, int):
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
                cap.set(cv2.CAP_PROP_FPS, fps)
        except (OSError, cv2.error):
            cap.release()
            raise
        return cap

    def read(self) -> Frame | None:
        if self._first_frame is not None:
            frame, self._first_frame = self._first_frame, None
            return frame
        try:
            ok, frame = self._cap.read()
        except cv2.error:
            if self._stream:
                raise OSError("camera stream read failed") from None
            raise
        return frame if ok and frame is not None and frame.size else None

    def close(self) -> None:
        try:
            self._cap.release()
        except cv2.error:
            if self._stream:
                raise OSError("camera stream close failed") from None
            raise


class FileSource:
    """A video file played in real time and looped, so it can stand in for a camera."""

    def __init__(self, path: str, clock: Clock = time.monotonic, sleep: Sleep = time.sleep):
        self._cap = cv2.VideoCapture(path)
        if not self._cap.isOpened():
            self._cap.release()
            raise OSError(f"cannot open video file {path!r}")
        fps = self._cap.get(cv2.CAP_PROP_FPS)
        self._pacer = Pacer(fps if 1 <= fps <= 240 else 30.0, clock, sleep)

    def read(self) -> Frame | None:
        self._pacer.wait()
        ok, frame = self._cap.read()
        if not ok:
            self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self._cap.read()
        return frame if ok else None

    def close(self) -> None:
        self._cap.release()


def fold(x: float, lo: float, hi: float) -> float:
    """Bounce `x` back into lo..hi as a ball bounces off the cushions."""
    span = hi - lo
    y = (x - lo) % (2 * span)
    return lo + (2 * span - y if y > span else y)


class TestPatternSource:
    """A generated table where the cue ball is hit every `period` seconds, rolls, slows down and stops.

    For trying the app, shot replays included, without any camera or clip. The first shot comes after
    `first` seconds; each one rolls for 2.5 to 4 s, bouncing off the cushions. The shot number in the band
    above the table changes when a shot starts, so a replay is easy to tell from the live picture. The
    table is drawn like the real one from above (wooden rails, cloth-covered cushions, pockets on the edge),
    so the shot detector finds its ball the same way.
    """

    __test__ = False  # not a pytest test class

    def __init__(
        self,
        width: int,
        height: int,
        fps: int,
        clock: Clock = time.monotonic,
        sleep: Sleep = time.sleep,
        first: float = 3.0,
        period: float = 11.0,
    ):
        self.width, self.height = width, height
        self.first, self.period = first, period
        self._pacer = Pacer(fps, clock, sleep)
        self._clock = clock
        self._start = clock()
        self.radius = max(4, height // 40)
        self.band = height // 10  # dark band above the table, for the label
        self.rail = max(4, height // 30)  # wooden rail
        self.cushion = max(3, height // 45)  # cloth-covered cushion inside the rail
        edge = self.rail + self.cushion + self.radius  # nearest a ball's centre gets to the picture's edge
        self.bounds = (edge, width - edge, self.band + edge, height - edge)  # x from, x to, y from, y to
        self._rests = [(width * 0.3, (self.band + height) * 0.5)]  # where the ball lies before each shot

    def roll_seconds(self, shot: int) -> float:
        """How long shot number `shot` (from 0) rolls."""
        return 2.5 + 0.75 * (shot % 3)

    def _shot_path(self, shot: int, rest: tuple[float, float], u: float) -> tuple[float, float]:
        """Where the ball is `u` seconds into shot number `shot`, starting from `rest`."""
        angle = 0.5 + 2.39996 * shot  # the golden angle, so every shot goes somewhere new
        distance = (0.8 + 0.4 * (shot % 2)) * self.width
        roll = self.roll_seconds(shot)
        done = 1 - (1 - min(u, roll) / roll) ** 2  # share of the distance covered, slowing down evenly
        x0, x1, y0, y1 = self.bounds
        x = fold(rest[0] + math.cos(angle) * distance * done, x0, x1)
        y = fold(rest[1] + math.sin(angle) * distance * done, y0, y1)
        return x, y

    def ball_at(self, t: float) -> tuple[tuple[float, float], int]:
        """The ball's position `t` seconds after the start, and the number of shots started by then."""
        if t < self.first:
            return self._rests[0], 0
        shot = int((t - self.first) // self.period)
        while len(self._rests) <= shot:  # where the earlier shots left the ball
            done = len(self._rests) - 1
            self._rests.append(self._shot_path(done, self._rests[done], math.inf))
        return self._shot_path(shot, self._rests[shot], t - self.first - shot * self.period), shot + 1

    def read(self) -> Frame | None:
        self._pacer.wait()
        (x, y), shots = self.ball_at(self._clock() - self._start)
        w, h, top = self.width, self.height, self.band
        frame = np.zeros((h, w, 3), np.uint8)
        frame[:top] = (30, 30, 30)
        frame[top:] = (20, 50, 90)  # wooden rails (BGR)
        r, c = self.rail, self.cushion
        frame[top + r : h - r, r : w - r] = (30, 90, 15)  # cushions: the cloth, a little darker
        frame[top + r + c : h - r - c, r + c : w - r - c] = (40, 110, 20)  # cloth green
        for px in (r + c, w // 2, w - r - c):
            for py in (top + r + c, h - r - c):
                cv2.circle(frame, (px, py), max(6, h // 22), (10, 10, 10), -1, cv2.LINE_AA)  # pockets
        cv2.circle(frame, (round(x), round(y)), self.radius, (245, 245, 245), -1, cv2.LINE_AA)
        scale = h / 360
        label = f"test pattern   shot {shots}" if shots else "test pattern"
        cv2.putText(
            frame, label, (int(20 * scale), int(top * 0.7)), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * scale,
            (200, 200, 200), max(1, int(scale)), cv2.LINE_AA,
        )  # fmt: skip
        return frame

    def close(self) -> None:
        pass


def open_source(
    spec: str, width: int = 1280, height: int = 720, fps: int = 30, controls: CameraControls | None = None
) -> Source:
    """Open a source from a command-line value.

    `spec` is a camera index (`0`), a stream URL (`http://...`, `rtsp://...`), a video file path, or
    `test` for the generated test pattern. Raises OSError when it cannot be opened. `controls` apply to a
    camera index only: a stream, a file and the test pattern have no camera settings to fix.
    """
    if spec == TEST_PATTERN:
        return TestPatternSource(width, height, fps)
    if spec.isdigit():
        return CameraSource(int(spec), width, height, fps, controls=controls)
    if "://" in spec:
        return CameraSource(spec, width, height, fps)
    if not Path(spec).is_file():
        raise OSError(f"{spec!r} is not a camera index, a stream URL, a video file or '{TEST_PATTERN}'")
    return FileSource(spec)


def source_opener(
    spec: str, width: int, height: int, fps: int, controls: CameraControls | None = None
) -> Callable[[], Source]:
    """Make an opener for one feed, with backend preference carried across reconnects. The controls are set
    again on every reconnect, since a camera that was unplugged starts on its automatic again."""
    if sys.platform != "win32" or not spec.isdigit():
        return partial(open_source, spec, width, height, fps, controls)

    target = int(spec)
    preferred_backend = cv2.CAP_MSMF

    def open_camera() -> CameraSource:
        nonlocal preferred_backend
        camera = CameraSource(
            target, width, height, fps, preferred_backend=preferred_backend, controls=controls
        )
        # If this connection stops delivering frames, try the other backend first on the next open.
        preferred_backend = cv2.CAP_DSHOW if camera.backend == cv2.CAP_MSMF else cv2.CAP_MSMF
        return camera

    return open_camera
