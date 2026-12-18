import numpy as np
import pytest
from pocket_events import detect_pockets
from trails import Path, Track

POCKET = [(0.8, 0.4, 0.025)]
WIDTH = 0.02


def track(number, whites, observations, rolled):
    seen = Track(number=number)
    for time, point in observations:
        seen.add(time, point, whites)
    path = Path(np.asarray(seen.points), seen.times[0], seen.times[-1], whites, track=number, rolled=rolled)
    return seen, path


def approach(number=1, whites=0.85):
    return track(
        number,
        whites,
        [(0.0, (0.50, 0.4)), (0.23, (0.68, 0.4)), (0.27, (0.73, 0.4)), (0.3, (0.79, 0.4))],
        rolled=0.15 if number == 1 else 0.26,
    )


def frames():
    return [(n / 30, frozenset()) for n in range(31)]


def observe(items, views):
    tracks, paths = zip(*items, strict=True)
    return detect_pockets(list(tracks), list(paths), POCKET, views, WIDTH, 0.12, 0.85)


def test_white_ball_that_started_the_shot_is_a_scratch():
    (event,) = observe([approach()], frames())
    assert event.kind == "scratch"
    assert event.time == pytest.approx(10 / 30)


def test_a_second_ball_can_pot_while_the_cue_stays_on_the_table():
    cue = track(1, 0.85, [(0, (0.45, 0.3)), (0.28, (0.55, 0.3)), (0.9, (0.62, 0.3))], rolled=0.15)
    (event,) = observe([cue, approach(2, 0.65)], frames())
    assert event.kind == "pot"


def test_a_white_ball_without_clear_cue_evidence_has_an_unknown_role():
    other = track(1, 0.85, [(0, (0.25, 0.25)), (0.26, (0.29, 0.25)), (0.9, (0.34, 0.25))], rolled=0.25)
    (event,) = observe([other, approach(2, 0.65)], frames())
    assert event.kind == "unknown"


@pytest.mark.parametrize("blocked", [None, frozenset({0})])
def test_a_hidden_pocket_cannot_confirm_a_disappearance(blocked):
    views = frames()
    views[10] = (10 / 30, blocked)
    assert observe([approach()], views) == ()


def test_camera_gap_cannot_confirm_a_disappearance():
    views = [(time, visible) for time, visible in frames() if not 0.32 <= time <= 0.55]
    assert observe([approach()], views) == ()


def test_a_ball_that_rolls_back_out_on_a_new_track_did_not_drop():
    returned = track(2, 0.85, [(0.59, (0.79, 0.4)), (0.9, (0.73, 0.4))], rolled=0.6)
    assert observe([approach(), returned], frames()) == ()


def test_disappearing_over_a_rail_away_from_a_pocket_is_not_a_pot():
    off_table = track(1, 0.85, [(0, (0.55, 0.2)), (0.26, (0.74, 0.2)), (0.3, (0.80, 0.2))], rolled=0.15)
    assert observe([off_table], frames()) == ()


def test_a_ball_that_stops_in_the_jaws_before_its_detection_drops_out_is_not_a_pot():
    hung = track(
        1,
        0.85,
        [(0, (0.55, 0.4)), (0.23, (0.77, 0.40)), (0.26, (0.78, 0.4)), (0.3, (0.781, 0.4))],
        rolled=0.15,
    )
    assert observe([hung], frames()) == ()
