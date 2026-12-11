import logging
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest
import sources
from sources import FileSource, Pacer, TestPatternSource, open_source


class FakeTime:
    """A clock that only moves when someone sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds


def test_pacer_spaces_frames_at_fps():
    t = FakeTime()
    pacer = Pacer(30, t.clock, t.sleep)
    for _ in range(31):
        pacer.wait()
    assert t.now == pytest.approx(1.0)


def test_pacer_does_not_burst_after_falling_behind():
    t = FakeTime()
    pacer = Pacer(10, t.clock, t.sleep)
    pacer.wait()
    t.now += 5.0  # a long stall
    pacer.wait()
    assert t.slept == 0.0
    pacer.wait()
    assert t.slept == pytest.approx(0.1)


def test_test_pattern_has_requested_size():
    t = FakeTime()
    src = TestPatternSource(320, 180, 30, t.clock, t.sleep)
    assert src.read().shape == (180, 320, 3)


def test_test_pattern_ball_is_still_between_shots_and_rolls_during_them():
    t = FakeTime()
    src = TestPatternSource(320, 180, 30, t.clock, t.sleep, first=2.0, period=10.0)
    assert src.ball_at(0.0) == src.ball_at(1.9)  # waiting for the first shot
    assert src.ball_at(1.9)[1] == 0 and src.ball_at(2.0)[1] == 1
    rolling = [src.ball_at(2.0 + i / 10)[0] for i in range(1, 20)]
    assert len(set(rolling)) == len(rolling)  # moves every frame
    stopped = 2.0 + src.roll_seconds(0)
    assert src.ball_at(stopped) == src.ball_at(11.9)  # still until the next shot
    assert src.ball_at(12.0)[0] == src.ball_at(11.9)[0] and src.ball_at(12.0)[1] == 2
    assert src.ball_at(12.1)[0] != src.ball_at(12.0)[0]
    x0, x1, y0, y1 = src.bounds
    for i in range(100):
        x, y = src.ball_at(i / 2)[0]
        assert x0 <= x <= x1 and y0 <= y <= y1  # stays on the cloth


def test_test_pattern_frames_only_change_while_the_ball_rolls():
    t = FakeTime()
    src = TestPatternSource(160, 90, 10, t.clock, t.sleep, first=1.0, period=6.0)
    frames = [src.read() for _ in range(60)]  # 6 s at 10 fps
    changed = [not np.array_equal(a, b) for a, b in zip(frames, frames[1:], strict=False)]
    assert not any(changed[:9])  # before the shot
    assert all(changed[10:30])  # rolling
    assert not any(changed[40:])  # stopped


@pytest.fixture
def clip(tmp_path):
    path = str(tmp_path / "clip.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for i in range(5):
        writer.write(np.full((48, 64, 3), i * 50, np.uint8))
    writer.release()
    return path


def test_file_source_plays_in_real_time_and_loops(clip):
    t = FakeTime()
    src = FileSource(clip, t.clock, t.sleep)
    frames = [src.read() for _ in range(7)]
    src.close()
    assert all(f is not None and f.shape == (48, 64, 3) for f in frames)
    assert t.now == pytest.approx(0.6)  # 7 frames at 10 fps
    assert abs(int(frames[5].mean()) - int(frames[0].mean())) < 5  # frame 6 is frame 1 again


def test_open_source_picks_the_kind(clip):
    assert isinstance(open_source("test", 64, 48, 30), TestPatternSource)
    src = open_source(clip)
    assert isinstance(src, FileSource)
    src.close()


def test_stream_errors_do_not_include_the_source_address(monkeypatch, caplog):
    address = "http://camera.example.org/private-path"
    monkeypatch.setattr(cv2, "VideoCapture", Mock(side_effect=cv2.error(address)))
    with pytest.raises(OSError, match="^cannot open camera stream$"):
        open_source(address)
    capture = Mock()
    capture.isOpened.return_value = True
    capture.read.side_effect = cv2.error(address)
    capture.release.side_effect = cv2.error(address)
    monkeypatch.setattr(cv2, "VideoCapture", Mock(return_value=capture))
    stream = open_source(address)
    with pytest.raises(OSError, match="^camera stream read failed$"):
        stream.read()
    with pytest.raises(OSError, match="^camera stream close failed$"):
        stream.close()
    assert address not in caplog.text


def test_open_source_rejects_unknown_value(tmp_path):
    with pytest.raises(OSError):
        open_source(str(tmp_path / "missing.mp4"))


@pytest.mark.parametrize("failure", [None, cv2.error("camera read failed")])
def test_windows_camera_falls_back_to_directshow(monkeypatch, caplog, failure):
    frame = np.ones((4, 8, 3), np.uint8)
    msmf, directshow = Mock(), Mock()
    msmf.read.return_value = (False, None)
    msmf.read.side_effect = failure
    directshow.read.return_value = (True, frame)

    def open_capture(index, backend):
        assert index == 0
        if backend == cv2.CAP_MSMF:
            return msmf
        assert backend == cv2.CAP_DSHOW
        msmf.release.assert_called_once()
        return directshow

    monkeypatch.setattr(sources, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cv2, "VideoCapture", open_capture)
    with caplog.at_level(logging.INFO):
        camera = open_source("0")
    assert "Media Foundation" in caplog.text
    assert "receiving frames through DirectShow" in caplog.text
    assert camera.read() is frame
    directshow.read.assert_called_once()
    camera.close()
    directshow.release.assert_called_once()


def _camera(accepts: set[int], initial: dict[int, float] | None = None) -> Mock:
    """A camera that reads frames and accepts only the controls in `accepts`, reporting what it was given."""
    values = dict(initial or {})
    cap = Mock()
    cap.isOpened.return_value = True
    cap.read.return_value = (True, np.ones((4, 8, 3), np.uint8))

    def set_prop(prop, value):
        if prop in accepts or prop in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT, cv2.CAP_PROP_FPS):
            values[prop] = value
            return True
        return False

    cap.set.side_effect = set_prop
    cap.get.side_effect = lambda prop: values.get(prop, -1.0)
    return cap


def test_camera_controls_fix_exposure_white_balance_and_gain(monkeypatch, caplog):
    def camera_for(temperature):
        return _camera({cv2.CAP_PROP_EXPOSURE, temperature, cv2.CAP_PROP_GAIN})

    cameras = {
        cv2.CAP_MSMF: camera_for(cv2.CAP_PROP_TEMPERATURE),
        cv2.CAP_DSHOW: camera_for(cv2.CAP_PROP_WB_TEMPERATURE),
    }
    monkeypatch.setattr(sources, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cv2, "VideoCapture", lambda index, backend: cameras[backend])
    controls = sources.CameraControls(exposure=-6, white_balance=4000, gain=10)
    reopen = sources.source_opener("0", 1920, 1080, 30, controls)
    with caplog.at_level(logging.INFO):
        for backend, temperature in (
            (cv2.CAP_MSMF, cv2.CAP_PROP_TEMPERATURE),
            (cv2.CAP_DSHOW, cv2.CAP_PROP_WB_TEMPERATURE),
        ):
            camera = reopen()
            assert camera.backend == backend
            cap = cameras[backend]
            assert cap.get(cv2.CAP_PROP_EXPOSURE) == -6
            assert cap.get(temperature) == 4000
            assert cap.get(cv2.CAP_PROP_GAIN) == 10
            assert cv2.CAP_PROP_AUTO_WB not in {call.args[0] for call in cap.set.call_args_list}
            camera.close()
    assert "exposure set to -6" in caplog.text
    assert "not accepted" not in caplog.text


def test_camera_controls_log_what_the_camera_refuses(monkeypatch, caplog):
    # This camera supports auto-mode switches and blue balance, but no temperature or exposure value.
    initial = {cv2.CAP_PROP_BACKEND: cv2.CAP_V4L2, cv2.CAP_PROP_AUTO_WB: 1, cv2.CAP_PROP_AUTO_EXPOSURE: 3}
    cap = _camera(
        {cv2.CAP_PROP_WHITE_BALANCE_BLUE_U, cv2.CAP_PROP_AUTO_WB, cv2.CAP_PROP_AUTO_EXPOSURE}, initial
    )
    monkeypatch.setattr(sources, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(cv2, "VideoCapture", lambda index, backend: cap)
    with caplog.at_level(logging.INFO):
        open_source("0", controls=sources.CameraControls(exposure=120, white_balance=4500, gain=3)).close()
    touched = {call.args[0] for call in cap.set.call_args_list}
    assert cv2.CAP_PROP_WHITE_BALANCE_BLUE_U not in touched
    cap.set.assert_any_call(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
    cap.set.assert_any_call(cv2.CAP_PROP_AUTO_WB, 0)
    assert cap.get(cv2.CAP_PROP_AUTO_EXPOSURE) == 3
    assert cap.get(cv2.CAP_PROP_AUTO_WB) == 1
    assert "white balance 4500 not accepted" in caplog.text
    assert "gain 3 not accepted" in caplog.text


@pytest.mark.parametrize("failure", [False, cv2.error("mode write failed")])
def test_v4l2_exposure_mode_failure_keeps_camera_open(monkeypatch, caplog, failure):
    cap = _camera(
        {cv2.CAP_PROP_EXPOSURE, cv2.CAP_PROP_GAIN},
        {cv2.CAP_PROP_BACKEND: cv2.CAP_V4L2, cv2.CAP_PROP_AUTO_EXPOSURE: 3},
    )
    set_prop = cap.set.side_effect

    def set_with_mode_failure(prop, value):
        if prop == cv2.CAP_PROP_AUTO_EXPOSURE:
            if isinstance(failure, cv2.error):
                raise failure
            return failure
        return set_prop(prop, value)

    cap.set.side_effect = set_with_mode_failure
    monkeypatch.setattr(sources, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(cv2, "VideoCapture", lambda index, backend: cap)
    camera = open_source("0", controls=sources.CameraControls(exposure=120, gain=3))
    assert camera.read() is not None
    assert cv2.CAP_PROP_EXPOSURE not in {call.args[0] for call in cap.set.call_args_list}
    assert cap.get(cv2.CAP_PROP_GAIN) == 3
    assert "exposure mode 1" in caplog.text
    camera.close()


def test_no_camera_controls_leave_the_camera_on_automatic(monkeypatch):
    cap = _camera(set())
    monkeypatch.setattr(sources, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cv2, "VideoCapture", lambda index, backend: cap)
    sources.source_opener("0", 1920, 1080, 30, sources.CameraControls())().close()
    touched = {call.args[0] for call in cap.set.call_args_list}
    assert touched == {cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT, cv2.CAP_PROP_FPS}
