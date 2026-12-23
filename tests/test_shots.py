import cv2
import numpy as np
import pytest
from shots import (
    Balls,
    BallTracker,
    ShotDetector,
    ShotSettings,
    along_cue,
    find_balls,
    moved_balls,
    packed_rack,
)
from table_area import LEARN_SECONDS, LEARN_STEP, TableLock

FPS = 30
W, H = 520, 370  # the size the detector works at, so the drawing is what it sees


def hsv_colour(h: int, s: int, v: int) -> tuple[int, int, int]:
    bgr = cv2.cvtColor(np.uint8([[[h, s, v]]]), cv2.COLOR_HSV2BGR)[0, 0]
    return tuple(int(c) for c in bgr)


# Colours measured on the office table's camera.
CLOTH = hsv_colour(95, 122, 252)
CUSHION = hsv_colour(93, 103, 188)
SHADOW = hsv_colour(95, 122, 150)
RAIL = (25, 25, 30)
FLOOR = (90, 140, 190)
SKIN = (120, 150, 210)
CUE = (60, 110, 160)
JEANS = hsv_colour(104, 120, 205)  # close enough to the cloth's hue to count as cloth
WHITE, RED, BLUE = (240, 240, 240), (40, 60, 220), hsv_colour(103, 157, 115)
LEFT, RIGHT, TOP, BOTTOM = 30, 490, 40, 330  # the cloth, inside the cushions


def table(
    balls=(), arm=None, cue=None, shadow=None, person=None, noise=0.0, rng=None, jeans=None
) -> np.ndarray:
    """The table from above. `balls` are (x, y, colour); the others are drawn over it when given."""
    frame = np.full((H, W, 3), FLOOR, np.uint8)
    if person is not None:  # someone walking past, on the floor beside the table
        cv2.rectangle(frame, (person, 0), (person + 40, 18), (60, 40, 40), -1)
    cv2.rectangle(frame, (LEFT - 24, TOP - 24), (RIGHT + 24, BOTTOM + 24), RAIL, -1)
    cv2.rectangle(frame, (LEFT - 8, TOP - 8), (RIGHT + 8, BOTTOM + 8), CUSHION, -1)
    cv2.rectangle(frame, (LEFT, TOP), (RIGHT, BOTTOM), CLOTH, -1)
    for px in (LEFT - 4, W // 2, RIGHT + 4):
        for py in (TOP - 4, BOTTOM + 4):
            cv2.circle(frame, (px, py), 14, (10, 10, 10), -1)  # pockets
    if jeans is not None:  # someone in jeans leaning on the rail at the bottom, a white button at `jeans`
        cv2.rectangle(frame, (200, BOTTOM + 8), (320, H), JEANS, -1)
        cv2.circle(frame, (round(jeans), 354), 6, WHITE, -1, cv2.LINE_AA)
    if shadow is not None:  # a player's shadow sliding over the cloth
        cv2.ellipse(frame, (round(shadow), 200), (60, 35), 0, 0, 360, SHADOW, -1)
    for x, y, colour in balls:
        cv2.circle(frame, (round(x), round(y)), 6, colour, -1, cv2.LINE_AA)
    if arm is not None:  # a forearm and hand reaching in over the cushion from the bottom
        cv2.ellipse(frame, (round(arm), 300), (22, 60), 15, 0, 360, SKIN, -1)
    if cue is not None:  # a cue being lined up over the cloth
        x = round(cue)
        cv2.line(frame, (x, 100), (x + 250, 360), CUE, 3)
    if noise:
        frame = np.clip(frame + rng.normal(0, noise, frame.shape), 0, 255).astype(np.uint8)
    return frame


STILL_BALLS = [(150, 120, RED), (350, 250, BLUE), (420, 100, WHITE)]


def run(frames, start: float = 0.0, settings: ShotSettings | None = None):
    """Feed frames at 30 fps; return the detector and (time reported, shot) for every shot."""
    detector = ShotDetector(settings)
    found = []
    for i, frame in enumerate(frames):
        t = start + i / FPS
        shot = detector.update(t, frame)
        if shot is not None:
            found.append((t, shot))
    return detector, found


def seconds(s: float) -> range:
    return range(round(s * FPS))


def still(s: float, **extra):
    return [table(STILL_BALLS, **extra) for _ in seconds(s)]


def rolling(s: float, x0: float = 100, y: float = 200, distance: float = 300, **extra):
    """The cue ball rolling along y, slowing down evenly and stopping after `s` seconds."""
    n = round(s * FPS)
    frames = []
    for i in range(1, n + 1):
        x = x0 + distance * (1 - (1 - i / n) ** 2)
        frames.append(table([*STILL_BALLS, (x, y, WHITE)], **extra))
    return frames


def stopped(s: float, x: float = 400, y: float = 200):
    return [table([*STILL_BALLS, (x, y, WHITE)]) for _ in seconds(s)]


def test_finds_every_ball_blue_on_blue_included():
    balls = find_balls(table([*STILL_BALLS, (40, 200, WHITE)]), ShotSettings())
    found = sorted((round(x), round(y)) for x, y in balls.centres)
    assert found == [(40, 200), (150, 120), (350, 250), (420, 100)]  # the first one against the cushion
    assert 10 <= balls.width <= 14


def test_balls_stretched_into_ovals_are_found():
    # --straighten stretches balls near the cushions: at the table up to 16 x 9 pixels on this picture (#38).
    frame = table(STILL_BALLS)
    for x, y in ((80, 150), (440, 300)):
        cv2.ellipse(frame, (x, y), (8, 4), 0, 0, 360, WHITE, -1, cv2.LINE_AA)
    found = sorted((round(x), round(y)) for x, y in find_balls(frame, ShotSettings()).centres)
    assert found == [(80, 150), (150, 120), (350, 250), (420, 100), (440, 300)]


def test_local_scale_accepts_a_small_ball_only_where_the_lens_compresses_it():
    frame = table()
    cv2.circle(frame, (65, 150), 3, WHITE, -1)
    cv2.circle(frame, (250, 150), 3, WHITE, -1)
    scale = np.ones((H, W), np.float32)
    scale[:, :100] = 0.65
    settings = ShotSettings()

    assert len(find_balls(frame, settings)) == 0
    balls = find_balls(frame, settings, local_scale=scale)
    np.testing.assert_allclose(balls.centres, [[65, 150]])
    assert balls.diameters[0] == balls.width < 7


def test_pockets_rails_people_and_arms_are_not_balls():
    frame = table(arm=200, cue=150, person=100, shadow=300)
    assert len(find_balls(frame, ShotSettings())) == 0


def test_a_ball_blurred_into_a_streak_is_a_streak_not_a_ball():
    # A ball rolling fast is blurred along its way (#40): as wide as a ball, but much longer.
    frame = table(STILL_BALLS)
    cv2.line(frame, (200, 200), (240, 230), WHITE, 10, cv2.LINE_AA)
    found = find_balls(frame, ShotSettings())
    assert len(found) == 3  # the still balls only: a streak never makes a shot
    (middle,) = found.streaks
    assert middle == pytest.approx([220, 215], abs=1)
    (direction,) = np.abs(found.directions)  # either way along it
    assert direction == pytest.approx([0.8, 0.6], abs=0.05)


def test_short_motion_blur_is_distinct_from_two_touching_balls():
    settings = ShotSettings()
    smeared = table(STILL_BALLS)
    cv2.line(smeared, (210, 183), (219, 182), WHITE, 10, cv2.LINE_AA)
    found = find_balls(smeared, settings)
    assert len(found) - len(found.blurred) == len(STILL_BALLS)
    assert len(found.blurred) == 1
    assert found.streaks == pytest.approx(np.array([[214.5, 182.5]]), abs=1)

    touching = table([*STILL_BALLS, (210, 183, WHITE), (221, 182, WHITE)])
    found = find_balls(touching, settings)
    assert len(found) == len(STILL_BALLS) + 2
    assert not found.blurred
    assert not len(found.streaks)


def test_cues_and_arms_are_not_streaks():
    frame = table([(420, 100, WHITE)], arm=200, cue=150)
    found = find_balls(frame, ShotSettings())
    assert len(found) == 1 and len(found.streaks) == 0


def locked(settings: ShotSettings | None = None) -> TableLock:
    """A table lock that has learnt the empty table."""
    lock = TableLock(settings or ShotSettings())
    for i in range(round(LEARN_SECONDS / LEARN_STEP)):
        lock.update(i * LEARN_STEP, table())
    assert lock.area is not None
    return lock


@pytest.mark.parametrize("with_cue_ball", [False, True])
def test_cue_bridge_to_a_reaching_hand_keeps_the_visible_ball(with_cue_ball):
    settings = ShotSettings()
    area = locked(settings).area
    expected = [(150, 120, RED), (350, 250, BLUE)]
    if with_cue_ball:
        expected.append((370, 100, WHITE))
    frame = table(expected)
    cv2.rectangle(frame, (390, 87), (519, 113), SKIN, -1)
    cv2.line(frame, (375, 100), (519, 100), CUE, 3)

    balls = find_balls(frame, settings, area)
    np.testing.assert_allclose(
        sorted(map(tuple, balls.centres)), sorted((x, y) for x, y, _ in expected), atol=1
    )
    nearby = balls.centres[sorted(balls.near_occlusion)]
    if with_cue_ball:
        np.testing.assert_allclose(nearby, [[370, 100]], atol=1)
    else:
        assert not len(nearby)


def test_on_the_locked_table_pockets_are_not_balls_and_a_ball_against_the_cushion_is():
    area = locked().area
    assert len(find_balls(table(), ShotSettings(), area)) == 0
    balls = find_balls(table([*STILL_BALLS, (40, 200, WHITE)]), ShotSettings(), area)
    assert sorted((round(x), round(y)) for x, y in balls.centres) == [
        (40, 200),
        (150, 120),
        (350, 250),
        (420, 100),
    ]


def test_tilted_ball_and_thin_diagonal_mark_at_the_cushion() -> None:
    frame = table()
    centre = (LEFT + 6, TOP + 25)
    cv2.ellipse(frame, centre, (10, 4), 40, 0, 360, WHITE, -1, cv2.LINE_AA)
    # This mark also has a ball-sized area, but is too elongated in its own orientation.
    cv2.ellipse(frame, (LEFT + 6, 180), (13, 2), 40, 0, 360, WHITE, -1, cv2.LINE_AA)
    found = find_balls(frame, ShotSettings(), locked().area)
    np.testing.assert_allclose(found.centres, [centre], atol=1)


def test_cue_ball_just_beyond_the_shaft_is_kept():
    frame = table([(230, 160, WHITE)])
    cv2.line(frame, (0, 160), (219, 160), CUE, 3)
    found = find_balls(frame, ShotSettings(), locked().area)
    np.testing.assert_allclose(found.centres, [(230, 160)], atol=1)


def test_a_row_of_balls_is_not_a_cue_shaft():
    foreground = np.zeros((100, 100), np.uint8)
    centres = [(20, 25), (33, 25), (46, 31)]
    radii = [7, 6, 7]
    for centre, radius in zip(centres, radii, strict=True):
        cv2.circle(foreground, centre, radius, 255, -1)

    assert not along_cue(foreground, np.array(centres), 2 * np.array(radii), smallest=6).any()


def test_something_of_the_cloths_colour_touching_the_table_does_not_make_it_bigger():
    frame = table(STILL_BALLS, jeans=260)
    # Taken alone, the jeans join the cloth and the button on them looks like a ball.
    assert (260, 354) in [(round(x), round(y)) for x, y in find_balls(frame, ShotSettings()).centres]
    found = sorted((round(x), round(y)) for x, y in find_balls(frame, ShotSettings(), locked().area).centres)
    assert found == [(150, 120), (350, 250), (420, 100)]


def test_someone_in_jeans_leaning_on_the_table_is_not_a_shot():
    # Review of #45: the button moving with them would have been a ball rolling.
    leaning = [table(STILL_BALLS, jeans=230 + 2 * i) for i in range(30)]
    detector = ShotDetector(table=locked())
    found = [s for i, f in enumerate(still(3) + leaning + still(3)) if (s := detector.update(i / FPS, f))]
    assert found == []
    assert detector.balls == 3


@pytest.mark.parametrize(
    ("x", "y", "dx", "dy"),
    [(250, 40, 16, 0), (493, 45, 0, 15)],
)
def test_motion_confined_to_a_pocket_or_its_outer_jaw_is_not_a_shot(x, y, dx, dy):
    detector = ShotDetector(table=locked())
    positions = [0.0] * len(seconds(2))
    positions += [i / FPS for i in seconds(1)]
    positions += [1.0] * len(seconds(2))
    for i, position in enumerate(positions):
        frame = table([(350, 200, WHITE), (x + dx * position, y + dy * position, RED)])
        assert detector.update(i / FPS, frame) is None
        assert detector.balls == 2  # still available to the layout and trails
        assert detector.moving_balls == 0


@pytest.mark.parametrize(
    ("x", "y", "dx", "dy"),
    [(260, 100, 0, -60), (493, 100, 0, 60)],
)
def test_ball_rolling_into_a_pocket_or_along_a_cushion_counts_as_a_shot(x, y, dx, dy):
    detector = ShotDetector(table=locked())
    positions = [0.0] * len(seconds(2))
    positions += [i / FPS for i in seconds(1)]
    positions += [1.0] * len(seconds(2))
    found = []
    for i, position in enumerate(positions):
        frame = table([(x + dx * position, y + dy * position, RED)])
        if shot := detector.update(i / FPS, frame):
            found.append(shot)
    assert len(found) == 1
    assert found[0].end >= 2.8


def test_the_detector_locks_the_table_once_it_has_learnt_it():
    detector, _ = run(still(LEARN_SECONDS + 0.5))
    area = detector.table.area
    assert area is not None
    # Someone in blue jeans against the rail later does not change it.
    run_on = [table(STILL_BALLS, jeans=260) for _ in seconds(2)]
    for i, frame in enumerate(run_on):
        detector.update(LEARN_SECONDS + 1 + i / FPS, frame)
    assert detector.table.area is area
    assert detector.balls == 3


def test_a_picture_without_cloth_has_no_balls():
    assert len(find_balls(np.zeros((H, W, 3), np.uint8), ShotSettings())) == 0


def test_moved_balls_pairs_each_ball_with_its_nearest():
    before = Balls(np.array([[100.0, 100.0], [200.0, 100.0]]), 12.0)
    now = Balls(np.array([[103.0, 100.0], [200.2, 100.0]]), 12.0)
    assert moved_balls(now, before, 0.15) == {0}  # 3 px is a quarter ball; 0.2 px is noise
    gone = Balls(np.array([[200.0, 100.0]]), 12.0)
    back = Balls(np.array([[100.0, 100.0], [200.0, 100.0]]), 12.0)
    assert moved_balls(back, gone, 0.15) == set()  # a ball coming back from under a hand did not move


def test_still_table_with_camera_noise_is_not_a_shot():
    rng = np.random.default_rng(1)
    detector, found = run([table(STILL_BALLS, noise=3, rng=rng) for _ in seconds(3)])
    assert found == [] and detector.balls == 3 and not detector.moving


def test_a_ball_that_rolls_and_stops_is_one_shot():
    # 1.5 s still first: the detector needs --shot-gap + --shot-jitter (1.3 s) of pictures before it counts.
    detector, found = run(still(1.5) + rolling(3) + stopped(3))
    assert len(found) == 1
    reported, shot = found[0]
    assert shot.start == pytest.approx(1.5, abs=0.05)
    assert shot.end == pytest.approx(4.5, abs=0.3)  # the ball crawls at the end
    assert reported == pytest.approx(shot.end + 1.5, abs=0.05)
    assert detector.balls == 4


@pytest.mark.parametrize(
    "what",
    [
        {"arm": 100},  # an arm reaching in over the cushion
        {"cue": 100},  # a cue being lined up
        {"shadow": 100},  # a shadow sliding over the cloth
        {"person": 0},  # someone walking past the table
    ],
)
def test_people_cues_and_shadows_moving_are_not_shots(what):
    ((key, x0),) = what.items()
    frames = [table(STILL_BALLS, **{key: x0 + 4 * i}) for i in seconds(4)]  # moving 120 px a second
    detector, found = run(still(1) + frames + still(3))
    assert found == [] and not detector.moving


def test_a_hand_covering_a_ball_and_lifting_off_is_not_a_shot():
    # The arm reaches over the blue ball (350, 250) for 2 s; the ball disappears, then comes back.
    covering = [table(STILL_BALLS, arm=350) for _ in seconds(2)]
    detector, found = run(still(1) + covering + still(3))
    assert found == [] and not detector.moving


def test_placing_the_cue_ball_by_hand_is_not_a_shot():
    detector = ShotDetector(table=locked())
    objects = STILL_BALLS[:2]
    resting = table([*objects, (300, 235, WHITE)])
    frames = [table(objects)] * FPS * 2
    for i in seconds(1):
        x = 180 + 4 * (i + 1)
        frame = table([*objects, (x, 235, WHITE)])
        cv2.ellipse(frame, (x, 315), (17, 66), 0, 0, 360, SKIN, -1)
        frames.append(frame)
    frames += [resting] * FPS * 2
    for i, frame in enumerate(frames):
        assert detector.update(i / FPS, frame) is None
        assert not detector.moving
        assert detector.balls == (2 if i < 2 * FPS else 3)

    # Once the hand is clear the placed ball can start a real shot, even without hitting another ball.
    frames = [table([*objects, (300 + 4 * (i + 1), 235, WHITE)], arm=120) for i in seconds(1)]
    frames += [frames[-1]] * FPS * 2
    shots = [shot for i, frame in enumerate(frames) if (shot := detector.update(5 + i / FPS, frame))]
    assert len(shots) == 1


def test_a_ball_released_by_hand_and_the_ball_it_hits_do_not_start_a_shot():
    detector = ShotDetector(table=locked())
    waiting = table([(270, 262, RED)])
    release = table([(190, 262, WHITE), (270, 262, RED)])
    cv2.rectangle(release, (156, 275), (180, H - 1), SKIN, -1)
    frames = [waiting] * FPS * 2 + [release]
    for i in range(1, 37):
        x = 190 + min(68, 3 * i)
        red_x = 270 + max(0, 3 * i - 68)
        frames.append(table([(x, 262, WHITE), (red_x, 262, RED)]))
    frames += [frames[-1]] * FPS * 2
    for i, frame in enumerate(frames):
        assert detector.update(i / FPS, frame) is None
        assert not detector.moving

    # The same ball can be struck after settling, with the bridge hand still near its starting spot.
    frames = []
    for i in range(1, 31):
        frame = table([(258, 262, WHITE), (310 + 4 * i, 262, RED)])
        cv2.rectangle(frame, (285, 275), (300, H - 1), SKIN, -1)
        frames.append(frame)
    frames += [frames[-1]] * FPS * 2
    start = 2 + 37 / FPS + 2
    shots = [shot for i, frame in enumerate(frames) if (shot := detector.update(start + i / FPS, frame))]
    assert len(shots) == 1


def test_a_cue_crossing_the_rail_does_not_hide_a_soft_shot():
    detector = ShotDetector(table=locked())

    def frame(cue_x: float) -> np.ndarray:
        image = table([*STILL_BALLS, (cue_x, 200, WHITE)])
        cv2.line(image, (0, 200), (142, 200), CUE, 3)
        return image

    roll = [frame(150 + 36 * (1 - (1 - i / 37) ** 2)) for i in range(1, 38)]
    frames = [frame(150)] * 45 + roll + [roll[-1]] * 60
    shots = [shot for i, image in enumerate(frames) if (shot := detector.update(i / FPS, image))]
    assert len(shots) == 1


def test_a_ball_released_beside_a_stationary_ball_is_still_handled():
    detector = ShotDetector(table=locked())
    waiting = table([(176, 262, RED)])
    release = table([(176, 262, RED), (190, 262, WHITE)])
    cv2.rectangle(release, (156, 275), (180, H - 1), SKIN, -1)
    roll = [table([(176, 262, RED), (190 + 3 * i, 262, WHITE)]) for i in range(1, 37)]
    frames = [waiting] * 45 + [release] + roll + [roll[-1]] * 60
    assert all(detector.update(i / FPS, image) is None for i, image in enumerate(frames))


def test_two_small_jumps_near_a_resting_position_do_not_start_a_shot(monkeypatch):
    observed = [200.0] * 60 + [203.5] * 7 + [200.0] * 29 + [204.5] * 7 + [200.0] * 60
    balls = iter(Balls(np.array([[x, 200.0]]), 12.0) for x in observed)
    monkeypatch.setattr("shots.find_balls", lambda *args: next(balls))
    _, found = run([table()] * len(observed))
    assert found == []


def test_a_shot_while_someone_moves_beside_the_table_ends_when_the_balls_stop():
    walking = [table(STILL_BALLS, person=4 * i) for i in seconds(1)]
    roll = rolling(3, person=120)
    after = [table([*STILL_BALLS, (400, 200, WHITE)], person=120 + 4 * i, arm=150) for i in seconds(3)]
    _, found = run(walking + roll + after)
    assert len(found) == 1
    assert found[0][1].end == pytest.approx(4.0, abs=0.3)


def test_shots_one_after_another():
    back = rolling(2, x0=400, distance=-250)
    _, found = run(still(1) + rolling(2) + stopped(3) + back + stopped(3, x=150))
    assert len(found) == 2


@pytest.mark.parametrize("rows", [(1, 2, 3, 2, 1), (1, 2, 3, 4, 5)])
@pytest.mark.parametrize(("racked", "scatters"), [(True, False), (True, True), (False, False)])
def test_break_tag_requires_a_rack_to_move(monkeypatch, rows, racked, scatters):
    rack = np.array(
        [
            (180 + (col - (count - 1) / 2) * 12, 100 + row * 10)
            for row, count in enumerate(rows)
            for col in range(count)
        ]
    )
    index = np.arange(len(rack))
    spread = np.column_stack((90 + (index % 5) * 55, 190 + (index // 5) * 40))
    start = rack if racked else spread
    initial = Balls(np.vstack((start, [270, 60])), 12)
    miss = [Balls(np.vstack((start, [270 - 3 * i, 60])), 12) for i in range(1, 31)]
    # The cue ball moves first. A weak break only displaces one ball at the edge of the rack.
    finish = spread if scatters else start.copy()
    if not scatters:
        finish[-1, 1] += 27
    contact = [
        Balls(np.vstack((start + (finish - start) * max(0, i - 12) / 18, [180, 60 + min(28, i * 4)])), 12)
        for i in range(1, 31)
    ]
    frames = [initial] * 60 + miss + [miss[-1]] * 90 + contact + [contact[-1]] * 90
    observations = iter(frames)
    monkeypatch.setattr("shots.find_balls", lambda *args: next(observations))
    _, found = run([table()] * len(frames))
    assert [shot.is_break for _, shot in found] == [False, racked]


def test_cluster_with_several_loose_balls_is_not_a_ready_rack():
    cluster = [
        (180 + (col - (count - 1) / 2) * 12, 100 + row * 10)
        for row, count in enumerate((1, 2, 3, 2, 1))
        for col in range(count)
    ]
    loose = [(100, 140), (250, 190), (300, 225)]
    assert not len(packed_rack(Balls(np.array([*cluster, *loose]), 12)))


def test_intermittent_rack_sightings_do_not_tag_a_break(monkeypatch):
    rows = (1, 2, 3, 2, 1)
    positions = np.array(
        [
            (180 + (col - (count - 1) / 2) * 12, 100 + row * 10)
            for row, count in enumerate(rows)
            for col in range(count)
        ]
    )
    packed = Balls(positions, 12)
    loose = Balls(positions * 2, 12)
    observations = iter([packed, packed, loose, packed, loose, packed])
    monkeypatch.setattr("shots.find_balls", lambda *args: next(observations))
    tracker = BallTracker(ShotSettings())
    frame = table()
    for i in range(6):
        tracker.measure(i / FPS, frame)
    assert not len(tracker.rack_before(6 / FPS))


def test_the_ball_must_stay_still_for_still_seconds_to_end_a_shot():
    # The ball stops for 1 s (less than --shot-still), then rolls on: still one shot.
    on = rolling(1, x0=250, distance=100)
    _, found = run(still(1) + rolling(1, distance=150) + stopped(1, x=250) + on + stopped(3, x=350))
    assert len(found) == 1
    assert found[0][1].duration == pytest.approx(3.0, abs=0.3)


def test_a_nudge_is_not_a_shot():
    nudge = [table([*STILL_BALLS, (100 + 3 * i, 200, WHITE)]) for i in range(5)]  # 15 px in 5 frames
    _, found = run(stopped(1, x=100) + nudge + stopped(3, x=115), settings=ShotSettings(shortest=0.5))
    assert found == []


def test_ball_movement_longer_than_longest_is_not_a_shot():
    racking = [table([*STILL_BALLS, (200 + 40 * np.sin(i / 6), 200, WHITE)]) for i in seconds(8)]
    _, found = run(still(1) + racking + still(3), settings=ShotSettings(longest=5.0))
    assert found == []


def test_a_gap_in_the_frames_drops_the_shot_under_way():
    detector, _ = run(still(1) + rolling(1))
    assert detector.moving
    for i, frame in enumerate(stopped(4)):  # the camera was away for 3 s and comes back with the ball still
        assert detector.update(5.0 + i / FPS, frame) is None
    assert not detector.moving


def jittering(s: float, rng, red: list[float] | None = None):
    """A white ball lying near the bottom cushion that the camera finds a few pixels off, back and forth, and
    misses in some frames: a shadow on the cloth beside it, as measured at the table (#38). `red` gives a red
    ball's x in each frame, rolling along y=200, while the white ball jitters."""
    frames = []
    for i in seconds(s):
        balls = list(STILL_BALLS)
        if red is not None:
            balls.append((red[i], 200, RED))
        if rng.random() < 0.6:
            balls.append((200, 312 + rng.choice([0, 2, 3]), WHITE))
        frames.append(table(balls))
    return frames


def test_a_ball_jittering_on_the_spot_is_not_a_shot():
    detector, found = run(jittering(20, np.random.default_rng(2)))
    assert found == [] and not detector.moving


def test_a_jittering_ball_does_not_stretch_a_shot():
    rng = np.random.default_rng(3)
    rolls = [100 + 300 * (1 - (1 - i / 60) ** 2) for i in range(1, 61)]  # 2 s, slowing down to a stop
    before, after = [100.0] * 60, [400.0] * 180
    frames = jittering(2, rng, red=before) + jittering(2, rng, red=rolls) + jittering(6, rng, red=after)
    _, found = run(frames)
    assert len(found) == 1
    assert found[0][1].duration == pytest.approx(2.0, abs=0.3)


def test_a_ball_rolling_along_another_balls_path_still_counts_as_moving():
    # A follow shot: the object ball rolls slowly (50 px/s, spots 1.7 px apart) from x 150 to 300 and stops;
    # the cue ball rolls 1 s behind it along the same line, on to x 280. It passes over the object ball's
    # spots of a second before, which are not a still ball's, so it keeps counting as moving (review of #45).
    frames = []
    for i in range(1, round(3.6 * FPS) + 1):
        t = i / FPS
        balls = [*STILL_BALLS, (150 + 50 * min(t, 3.0), 200, RED), (100 + 50 * t, 200, WHITE)]
        frames.append(table(balls))
    after = [table([*STILL_BALLS, (300, 200, RED), (280, 200, WHITE)]) for _ in seconds(3)]
    before = [table([*STILL_BALLS, (150, 200, RED), (100, 200, WHITE)]) for _ in seconds(2)]
    _, found = run(before + frames + after)
    assert len(found) == 1
    assert found[0][1].duration == pytest.approx(3.6, abs=0.3)


def test_a_ball_rolling_straight_back_over_its_path_is_one_shot():
    # Hit straight at the cushion: out at 300 px/s, then back the same way, slowing down to a stop.
    out = [table([*STILL_BALLS, (100 + 10 * i, 200, WHITE)]) for i in range(1, 31)]
    back = [table([*STILL_BALLS, (400 - 300 * (1 - (1 - i / 60) ** 2), 200, WHITE)]) for i in range(1, 61)]
    _, found = run(stopped(1, x=100) + out + back + stopped(3, x=100))
    assert len(found) == 1
    assert found[0][1].duration == pytest.approx(3.0, abs=0.3)


@pytest.mark.parametrize(("move", "found"), [(0.15, 1), (1.0, 0)])
def test_move_decides_how_slow_a_ball_still_counts(move, found):
    # A slow ball: 15 px/s, about 6 cm/s on the office table.
    slow = [table([*STILL_BALLS, (100 + 15 * i / FPS, 200, WHITE)]) for i in seconds(3)]
    _, shots = run(stopped(1, x=100) + slow + stopped(3, x=145), settings=ShotSettings(move=move))
    assert len(shots) == found
