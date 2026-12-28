from types import SimpleNamespace

import numpy as np
import pytest
from history import FrameHistory
from shot_replay import Clip, ClipSettings, ShotReplay, clip_for
from shots import Balls, Shot, ShotDetector, ShotSettings
from sources import TestPatternSource


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_clip_runs_from_before_the_motion_to_after_it():
    clip = clip_for(Shot(10.0, 14.0), 1, ClipSettings(before=1.0, after=0.5, longest=10.0))
    assert (clip.start, clip.end) == (9.0, 14.5)


def test_a_long_shot_keeps_its_start_and_is_cut_off():
    clip = clip_for(Shot(10.0, 25.0), 1, ClipSettings())
    assert (clip.start, clip.end, clip.duration) == (9.0, 17.0, 8.0)


def test_the_clip_starts_no_earlier_than_the_oldest_picture():
    clip = clip_for(Shot(10.0, 25.0), 1, ClipSettings(before=1.0, longest=6.0), oldest=12.0)
    assert (clip.start, clip.end) == (12.0, 18.0)


def test_replays_of_very_long_shots_start_in_memory():
    shots = ShotReplay(history=20.0)
    clip = shots.add(Shot(0.0, 19.0), now=20.5)
    assert clip.start == 1.5  # 20 s back from 20.5 s, plus a second, and not -1 s


@pytest.mark.parametrize(
    ("before", "history", "starting_balls"),
    [(1.0, None, 2), (0.2, None, 5), (1.0, 4.0, 5), (0.0, None, None)],
)
def test_starting_ball_count_uses_the_retained_preroll(monkeypatch, before, history, starting_balls):
    replays = ShotReplay(clip=ClipSettings(before=before), history=history, trails=False)
    clips = []
    replays.add_clip_listener(lambda clip, now: clips.append(clip))
    few = Balls(np.array([[80, 90], [150, 260]]), 12)
    extras = np.array([[190, 90], [240, 90], [290, 90]])
    many = Balls(np.vstack((few.centres, extras)), 12)
    moving = [Balls(np.vstack(([80, 90], [150 + 3 * i, 260], extras)), 12) for i in range(1, 31)]
    observations = iter([few] * 47 + [many] * 13 + moving + [moving[-1]] * 90)
    monkeypatch.setattr("shots.find_balls", lambda *args: next(observations))
    frame = np.zeros((32, 32, 3), dtype=np.uint8)
    for i in range(180):
        replays.on_frame(i / 30, frame)
    assert len(clips) == 1
    assert clips[0].starting_balls == starting_balls


def test_shot_plays_once_at_normal_speed_then_returns_to_live():
    clock = Clock()
    shots = ShotReplay(clip=ClipSettings(before=1.0, after=0.5, longest=10.0), clock=clock)
    assert shots.frame_time(0.0) is None and shots.status(0.0)["replay"] is None
    clip = shots.add(Shot(10.0, 13.0), now=14.5)
    assert clip == Clip(1, 9.0, 13.5)
    assert shots.frame_time(14.5) == 9.0
    assert shots.frame_time(16.5) == 11.0  # 2 s later, 2 s further into the clip
    assert shots.status(16.5) == {
        "shots": 1,
        "moving": False,
        "balls": 0,
        "moving_balls": 0,
        "replay": {"shot": 1, "started_at": 14.5, "position": 2.0, "duration": 4.5},
    }
    assert shots.frame_time(18.9) == pytest.approx(13.4)
    assert shots.status(19.0)["replay"] is None
    assert shots.frame_time(19.0) is None


def test_a_background_detection_keeps_capture_times_and_starts_playback_when_ready(monkeypatch):
    clock = Clock()
    clock.now = 15.0
    shots = ShotReplay(clock=clock, background_detection=True)
    examined, reported = [], []
    shot = Shot(10.0, 13.0)

    def detect(timestamp, frame):
        examined.append(timestamp)
        return shot

    monkeypatch.setattr(shots.detector, "update", detect)
    shots.add_listener(lambda result, now: reported.append((result.start, result.end, now)))
    shots.on_frame(14.5, np.zeros((32, 32, 3), dtype=np.uint8))

    assert examined == [14.5]
    assert reported == [(10.0, 13.0, 15.0)]
    assert shots.frame_time(15.0) == 9.0
    assert shots.status(15.0)["replay"]["position"] == 0.0


def test_background_detection_with_expired_footage_reports_the_shot_without_replaying_it(monkeypatch):
    clock = Clock()
    clock.now = 40.0
    shots = ShotReplay(clock=clock, history=10.0, background_detection=True)
    archived, older_loads, reported = [], [], []
    shots.replay_sources(lambda t: t >= 30.0, older_loads.append)
    shots.add_clip_listener(lambda clip, now: archived.append(clip))
    shots.add_listener(lambda result, now: reported.append((result.start, result.end, now)))
    monkeypatch.setattr(shots.detector, "update", lambda t, frame: Shot(10.0, 13.0))

    shots.on_frame(14.5, np.zeros((32, 32, 3), dtype=np.uint8))

    assert reported == [(10.0, 13.0, 40.0)]
    assert archived == []
    assert shots.frame_time(40.0) is None
    assert not shots.replay_last()
    assert [clip.number for clip in older_loads] == [1]


@pytest.mark.parametrize("first_buffered", [9.5, 14.0])
def test_background_detection_uses_retained_shot_footage(monkeypatch, first_buffered):
    clock = Clock()
    clock.now = 15.0
    shots = ShotReplay(clock=clock, background_detection=True)
    archived = []
    shots.replay_sources(lambda t: t >= first_buffered, None)
    shots.add_clip_listener(lambda clip, now: archived.append(clip))
    monkeypatch.setattr(shots.detector, "update", lambda t, frame: Shot(10.0, 13.0))

    shots.on_frame(14.5, np.zeros((32, 32, 3), dtype=np.uint8))

    if first_buffered == 9.5:
        assert shots.frame_time(15.0) == 10.0
        assert [(clip.start, clip.end) for clip in archived] == [(10.0, 13.5)]
    else:
        assert shots.frame_time(15.0) is None
        assert archived == []


def test_pocket_result_appears_only_after_that_moment_in_the_buffered_replay():
    replays = ShotReplay(history=5, trails=False)
    replays._pocket_table = SimpleNamespace(size=(500, 300), pockets=[(400, 200, 12)])
    for frame in range(38):
        t = frame / 30
        x = 340 + 7 * max(0, frame - 1)
        if frame <= 9:
            found = Balls(np.array([[x, 200.0]]), 10, np.array([0.9]), picture_width=500)
        else:
            found = Balls(np.zeros((0, 2)), 0, picture_width=500)
        replays._tracks.add(t, found)
        replays._pocket_views.push(t, frozenset())
    clip = replays.add(Shot(0.07, 0.4), now=1.25)
    (event,) = clip.pocket_events
    before_drop = 1.25 + event.time - clip.start - 0.05
    assert replays.status(before_drop)["replay"]["pocket_events"] == []
    assert replays.status(before_drop + 0.1)["replay"]["pocket_events"] == [{"kind": "scratch", "pocket": 0}]


def test_pocket_analysis_failure_still_plays_the_shot_and_notifies_listeners(monkeypatch):
    replays = ShotReplay()
    replays._pocket_table = SimpleNamespace(size=(500, 300), pockets=[(400, 200, 12)])
    replays._pocket_views.push(3.5, frozenset())
    shots, clips = [], []
    replays.add_listener(lambda shot, now: shots.append(shot))
    replays.add_clip_listener(lambda clip, now: clips.append(clip))

    def broken(*args):
        raise RuntimeError("pocket analysis failed")

    monkeypatch.setattr(replays._tracks, "pocket_events", broken)
    shot = Shot(0.0, 2.0)
    clip = replays.add(shot, now=3.5)
    assert shots == [shot]
    assert clips == [clip]
    assert replays.status(3.5)["replay"]["shot"] == clip.number
    assert clip.pocket_events == ()


def test_a_shot_found_during_a_replay_does_not_cut_it_off():
    clock = Clock()
    shots = ShotReplay(clip=ClipSettings(before=1.0, after=0.5, longest=6.0), clock=clock)
    first = shots.add(Shot(0.0, 5.0), now=6.5)  # replays -1 to 5 s, from 6.5 to 12.5 s
    second = shots.add(Shot(7.0, 8.0), now=9.8)  # 3.3 s into the first replay (#39)
    assert shots.status(9.8)["replay"] == {"shot": 1, "started_at": 6.5, "position": 3.3, "duration": 6.0}
    assert shots.frame_time(12.0) == pytest.approx(first.start + 5.5)
    assert shots.status(12.6)["replay"] is None and shots.status(12.6)["shots"] == 2  # played to its end
    clock.now = 13.0
    assert shots.replay_last()  # the shot found during the replay is the last shot
    assert shots.status(13.0)["replay"]["shot"] == second.number == 2


def test_a_shot_found_after_the_replay_has_played_is_replayed():
    shots = ShotReplay(clip=ClipSettings(before=1.0, after=0.5, longest=6.0))
    shots.add(Shot(0.0, 5.0), now=6.5)
    shots.add(Shot(13.0, 14.0), now=15.5)
    assert shots.status(15.5)["replay"]["shot"] == 2


def test_a_shot_found_after_skip_is_replayed():
    clock = Clock()
    shots = ShotReplay(clock=clock)
    shots.add(Shot(0.0, 5.0), now=6.5)
    clock.now = 7.0
    assert shots.skip()
    shots.add(Shot(7.5, 8.0), now=9.5)
    assert shots.status(9.5)["replay"]["shot"] == 2


def test_listeners_hear_of_every_shot_even_if_one_fails():
    shots = ShotReplay()
    heard = []

    def broken(_shot, _now):
        raise RuntimeError("database locked")

    shots.add_listener(broken)
    shots.add_listener(lambda shot, now: heard.append((shot, now)))
    clip = shots.add(Shot(0.0, 2.0), now=3.5)
    assert heard == [(Shot(0.0, 2.0), 3.5)] and clip.number == 1
    assert shots.status(3.5)["replay"] is not None  # the replay plays regardless


def test_skip_and_replay_last_shot():
    clock = Clock()
    shots = ShotReplay(clock=clock)
    assert not shots.replay_last() and not shots.skip()
    shots.add(Shot(0.0, 2.0), now=3.5)
    clock.now = 4.0
    assert shots.skip()
    assert shots.status(4.0)["replay"] is None and shots.frame_time(4.0) is None
    clock.now = 20.0
    assert shots.replay_last()
    assert shots.status(20.0)["replay"] == {"shot": 1, "started_at": 20.0, "position": 0.0, "duration": 3.5}
    assert shots.frame_time(21.0) == pytest.approx(0.0)  # from 1 s before the shot again
    clock.now = 30.0
    assert not shots.skip()  # already played


def test_on_frame_replays_shots_found_by_the_detector():
    t = FakeTime()
    source = TestPatternSource(320, 180, 15, t.clock, t.sleep, first=1.0, period=20.0)
    shots = ShotReplay(ShotDetector(ShotSettings(still=1.0)), clock=t.clock)
    while t.now < 3.0:  # the ball is still rolling
        shots.on_frame(t.now, source.read())
    status = shots.status(t.now)
    assert status["shots"] == 0 and status["moving"] and status["balls"] == 1
    while t.now < 6.0:  # it stopped after 2.5 s, and 1 s later the shot is over
        shots.on_frame(t.now, source.read())
    status = shots.status(t.now)
    assert status["shots"] == 1 and status["replay"]["shot"] == 1


def test_frame_history_finds_the_frame_shown_at_a_moment():
    history = FrameHistory(seconds=2.0)
    assert history.at(0.0) is None
    for i in range(40):  # 5 s at 8 fps
        history.push(i / 8, i)
    assert len(history) == 17  # 2 s, both ends included
    assert history.at(4.0) == 32
    assert history.at(4.1) == 32
    assert history.at(99.0) == 39
    assert history.at(2.0) is None  # no longer kept
    history.clear()
    assert history.at(4.0) is None


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_test_pattern_shots_are_detected_and_replayed():
    """The `--camera test` ball is hit every `period` seconds: each hit is found as one shot."""
    t = FakeTime()
    source = TestPatternSource(640, 360, 15, t.clock, t.sleep, first=2.0, period=9.0)
    shots = ShotReplay(clock=t.clock)
    for _ in range(int(30 * 15)):  # 30 s at 15 fps
        shots.on_frame(t.now, source.read())
    status = shots.status(t.now)
    assert status["shots"] == 3  # hit at 2, 11 and 20 s; the next one at 29 s is not over yet
    clip = shots._last
    # The third shot rolls for source.roll_seconds(2) and starts at 20 s.
    assert clip.start == pytest.approx(20.0 - 1.0, abs=0.1)
    assert clip.end == pytest.approx(20.0 + source.roll_seconds(2) + 0.5, abs=0.4)
