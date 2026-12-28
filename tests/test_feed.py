import logging
import threading
import time
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
import sources
from feed import Feed
from frames import make_transform
from options import make_feed, make_feeds
from web import parse_args


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def solid(value: int) -> np.ndarray:
    return np.full((24, 32, 3), value, np.uint8)


def test_feed_returns_live_and_delayed_frames():
    clock = Clock()
    feed = Feed("t", lambda: None, delay=2.0, jpeg_quality=0, clock=clock)
    for i in range(50):  # 5 s at 10 fps
        clock.now = i / 10
        feed.add_frame(solid(i))
    assert feed.live()[0, 0, 0] == 49
    assert feed.delayed(clock.now)[0, 0, 0] == 29  # 2 s earlier


def test_feed_is_buffering_at_start():
    clock = Clock()
    feed = Feed("t", lambda: None, delay=2.0, clock=clock)
    feed.add_frame(solid(1))
    clock.now = 0.5
    assert feed.delayed(clock.now) is None
    assert feed.buffered_seconds(clock.now) == 0.5


def test_feed_applies_transform_and_compression():
    clock = Clock()
    feed = Feed("t", lambda: None, delay=1.0, transform=lambda f: f[:10], jpeg_quality=80, clock=clock)
    feed.add_frame(solid(100))
    clock.now = 2.0
    feed.add_frame(solid(100))
    out = feed.delayed(clock.now)
    assert out.shape == (10, 32, 3)
    assert abs(int(out.mean()) - 100) <= 2


@pytest.mark.parametrize(("cap", "shape"), [(None, (240, 160)), ("80", (120, 80)), ("200", (240, 160))])
def test_table_output_width_applies_after_framing_and_only_to_the_table(cap, shape):
    argv = ["--camera", "test", "--stroke", "test", "--crop", "0,0,240,160", "--rotate", "90",
            "--shot-width", "80"]  # fmt: skip
    if cap is not None:
        argv.extend(["--table-output-width", cap])
    args = parse_args(argv)
    table, stroke = make_feeds(args)
    assert stroke is not None
    frame = np.full((240, 320, 3), 100, np.uint8)
    table.add_frame(frame)
    stroke.add_frame(frame)
    assert cv2.imdecode(np.frombuffer(table.live_item(), np.uint8), cv2.IMREAD_COLOR).shape == (*shape, 3)
    assert stroke.live().shape == frame.shape


class FlakySource:
    """Gives a few frames, then stops, like a camera that gets unplugged."""

    def __init__(self, frames: int, failure: Exception | None = None) -> None:
        self.left = frames
        self.failure = failure

    def read(self):
        time.sleep(0.001)
        if self.left == 0:
            if self.failure is not None:
                raise self.failure
            return None
        self.left -= 1
        return solid(7)

    def close(self) -> None:
        pass


@pytest.mark.parametrize("failure", [None, cv2.error("camera unplugged")])
def test_feed_reconnects_after_losing_the_source(failure):
    opened = []

    def open_source():
        opened.append(1)
        if len(opened) == 2:
            raise OSError("camera gone")
        return FlakySource(3, failure)

    feed = Feed("t", open_source, delay=1.0, retry_seconds=0.01)
    feed.start()
    deadline = time.monotonic() + 5
    while len(opened) < 4 and time.monotonic() < deadline:
        time.sleep(0.01)
    feed.stop()
    assert len(opened) >= 4


@pytest.mark.parametrize("failure", [(False, None), cv2.error("camera read failed")])
def test_windows_feed_tries_directshow_after_losing_media_foundation(monkeypatch, failure):
    msmf_frame, directshow_frame = solid(7), solid(9)
    msmf, directshow = Mock(), Mock()
    msmf.read.side_effect = [(True, msmf_frame), (True, msmf_frame), failure]
    directshow.read.return_value = (True, directshow_frame)
    capture = Mock(side_effect=[msmf, directshow])
    monkeypatch.setattr(sources, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cv2, "VideoCapture", capture)

    frames = []

    def watch(_time, frame):
        frames.append(int(frame[0, 0, 0]))
        if frame is directshow_frame:
            feed._stop.set()

    args = SimpleNamespace(width=32, height=24, fps=30, delay=1, jpeg_quality=0)
    feed = make_feed("table", "0", args, lambda frame: frame, on_frame=watch)
    monkeypatch.setattr(feed._stop, "wait", Mock())
    feed._run()

    assert [attempt.args for attempt in capture.call_args_list] == [(0, cv2.CAP_MSMF), (0, cv2.CAP_DSHOW)]
    assert frames == [7, 7, 9]
    assert feed.error is None
    msmf.release.assert_called_once()


@pytest.mark.parametrize("quality", [0, 85])
def test_feed_reconnects_when_a_frame_is_too_small_for_the_crop(monkeypatch, quality):
    normal, small = solid(7), solid(3)[:, :8]
    first = Mock()
    first.read.side_effect = [normal, small]
    second = Mock()
    second.read.return_value = normal
    sources_to_open = iter((first, second))
    received = []

    def watch(_now, frame):
        received.append(frame)
        if len(received) == 2:
            feed._stop.set()

    def before_retry(_timeout):
        if not feed._stop.is_set():
            assert feed.live_item() is None
            assert "processing frames failed" in feed.error

    feed = Feed(
        "table", lambda: next(sources_to_open), delay=1, transform=make_transform(crop=(10, 0, 10, 10)),
        on_frame=watch, jpeg_quality=quality,
    )  # fmt: skip
    monkeypatch.setattr(feed._stop, "wait", before_retry)
    feed._run()

    assert len(received) == 2
    assert feed.error is None
    first.close.assert_called_once()
    second.close.assert_called_once()


@pytest.mark.parametrize(
    ("crop", "message"),
    [(None, "table: 32x24 at 10.0 fps"), ((0, 0, 16, 12), "table: 32x24 at 10.0 fps (output 16x12)")],
)
def test_feed_logs_the_real_frame_rate_once(caplog, crop, message):
    clock = Clock()
    feed = Feed(
        "table", lambda: None, delay=1.0, transform=make_transform(crop=crop), jpeg_quality=0, clock=clock
    )
    with caplog.at_level(logging.INFO, logger="feed"):
        for i in range(200):  # 20 s at 10 fps
            clock.now = i / 10
            feed.add_frame(solid(1))
    reports = [r.getMessage() for r in caplog.records if "fps" in r.getMessage()]
    assert reports == [message]


def test_feed_hands_out_buffered_items_without_decoding():
    clock = Clock()
    feed = Feed("t", lambda: None, delay=1.0, jpeg_quality=80, clock=clock)
    assert feed.live_item() is None and feed.delayed_item(0) is None
    feed.add_frame(solid(10))
    first = feed.live_item()
    assert isinstance(first, bytes) and feed.live_item() is first  # same object until a new frame
    clock.now = 1.5
    feed.add_frame(solid(20))
    assert feed.delayed_item(clock.now) is first
    assert feed.live_item() is not first


def test_feed_keeps_history_for_shot_replays():
    clock = Clock()
    feed = Feed("t", lambda: None, delay=1.0, jpeg_quality=0, clock=clock, history=3.0)
    assert feed.item_at(0.0) is None
    for i in range(40):  # 5 s at 8 fps
        clock.now = i / 8
        feed.add_frame(solid(i))
    assert feed.item_at(2.5)[0, 0, 0] == 20
    assert feed.item_at(1.0) is None  # older than the history
    assert Feed("t", lambda: None, delay=1.0).item_at(0.0) is None  # no history kept


def test_clip_ignores_expired_frames_when_the_source_stops_delivering():
    clock = Clock()
    feed = Feed("stroke", lambda: None, delay=1, history=10, clock=clock)
    feed.add_frame(solid(7))
    clock.now = 12
    assert feed.clip_frames(11, clock.now) == []


def test_feed_shows_every_frame_to_its_watcher_and_survives_its_errors(caplog):
    clock = Clock()
    seen = []

    def watcher(t, frame):
        seen.append((t, int(frame[0, 0, 0])))
        if len(seen) > 1:
            raise ValueError("bug")

    feed = Feed("t", lambda: None, delay=1.0, transform=lambda f: f + 1, clock=clock, on_frame=watcher)
    with caplog.at_level(logging.ERROR, logger="feed"):
        for i in range(4):
            clock.now = i / 8
            feed.add_frame(solid(i))
    assert seen == [(0.0, 1), (0.125, 2), (0.25, 3), (0.375, 4)]  # transformed, with the feed's time
    assert len([r for r in caplog.records if "watcher" in r.getMessage()]) == 1  # logged once
    assert feed.live()[0, 0, 0] == 4


def test_slow_background_watcher_samples_latest_without_holding_up_video():
    clock = Clock()
    frames = Queue()
    source = Mock()
    started, release, recorded, caught_up = (threading.Event() for _ in range(4))
    video, watched = [], []

    def transform(frame):
        clock.now += 0.005  # the timestamp must precede even a slow transform
        return frame

    def record(timestamp, frame):
        video.append((timestamp, int(frame[0, 0, 0])))

    def watch(timestamp, frame):
        watched.append((timestamp, int(frame[0, 0, 0])))
        if len(watched) == 1:
            started.set()
            release.wait(5)
        else:
            caught_up.set()

    def read():
        if len(video) == 4:
            recorded.set()
        frame = frames.get()
        if frame is not None:
            clock.now = int(frame[0, 0, 0]) / 60
        return frame

    source.read.side_effect = read
    feed = Feed(
        "table", lambda: source, delay=1, transform=transform, jpeg_quality=0, clock=clock, history=3,
        on_frame=record, on_latest_frame=watch,
    )  # fmt: skip
    feed.start()
    try:
        frames.put(solid(0))
        assert started.wait(5)
        for i in range(1, 4):
            frames.put(solid(i))
        assert recorded.wait(5)
        assert video == [(i / 60, i) for i in range(4)]
        assert watched == [(0.0, 0)]
        assert [(t, int(frame[0, 0, 0])) for t, frame in feed.clip_frames(0, 1)] == video
        assert feed.live()[0, 0, 0] == 3
        assert feed.delayed_item(0.999) is None
        assert feed.delayed_item(1.0)[0, 0, 0] == 0
        release.set()
        assert caught_up.wait(5)
        assert watched == [(0.0, 0), (3 / 60, 3)]
    finally:
        release.set()
        frames.put(None)
        feed.stop()
