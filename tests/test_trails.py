from dataclasses import replace

import cv2
import numpy as np
import pytest
from frames import as_jpeg, decode
from shot_replay import ClipSettings, ShotReplay
from shots import Balls, Shot, ShotDetector, ShotSettings, find_balls
from sources import TestPatternSource
from test_shot_replay import FakeTime
from test_shots import FPS, RED, STILL_BALLS, WHITE, table
from trails import CUE_COLOUR, OTHER_COLOUR, Path, Trails, mark_cue_ball

PICTURE = 520  # pixels: the width of the small picture the balls are found on
BALL = 12.0  # pixels


def balls(*found: tuple[float, float, float]) -> Balls:
    """Balls at (x, y) pixels in the small picture, with how white each is."""
    centres = np.array([(x, y) for x, y, _ in found], float).reshape(-1, 2)
    return Balls(centres, BALL, np.array([w for _, _, w in found], float), PICTURE)


def with_streaks(found: Balls, *streaks: tuple[float, float, float, float]) -> Balls:
    """`found` and streaks with their middles at (x, y) pixels, running along (dx, dy) (a unit vector)."""
    middles = np.array([(x, y) for x, y, _, _ in streaks], float).reshape(-1, 2)
    directions = np.array([(dx, dy) for _, _, dx, dy in streaks], float).reshape(-1, 2)
    return replace(found, streaks=middles, directions=directions)


def play(trails: Trails, frames: list[Balls], start: float = 0.0) -> float:
    """Add `frames` at 30 fps from `start`; the time of the last one."""
    t = start
    for i, found in enumerate(frames):
        t = start + i / FPS
        trails.add(t, found)
    return t


def test_the_white_ball_is_the_whitest():
    found = find_balls(table([(150, 120, RED), (420, 100, WHITE)]), ShotSettings())
    red, white = sorted(zip(found.centres[:, 0], found.whiteness, strict=True))
    assert white[1] > 0.8 and red[1] < 0.3
    assert found.picture_width == PICTURE


def test_only_balls_that_rolled_get_a_trail_and_the_cue_ball_is_white():
    trails = Trails()
    # The cue ball rolls 200 px to the right in 1 s and hits a red, which rolls on; a yellow stays put but
    # jitters a little.
    frames = []
    for i in range(30):
        cue = (100 + 200 * i / 30, 200, 0.85)
        red = (305 + 4 * max(0, i - 15), 200, 0.15)
        yellow = (400 + 0.3 * (i % 2), 100, 0.3)
        frames.append(balls(cue, red, yellow))
    end = play(trails, frames)
    paths = trails.paths(0.0, end)
    assert [p.cue for p in paths] == [False, True]  # the red, then the cue ball on top
    red, cue = paths
    assert cue.points[0] == pytest.approx([100 / PICTURE, 200 / PICTURE])
    assert cue.points[-1][0] == pytest.approx((100 + 200 * 29 / 30) / PICTURE)
    assert red.points[-1][0] == pytest.approx((305 + 4 * 14) / PICTURE)


def test_a_trail_runs_from_the_clips_start_to_the_moment_shown():
    trails = Trails()
    end = play(trails, [balls((100 + 5 * i, 200, 0.85)) for i in range(60)])  # 2 s, 150 px a second
    (path,) = trails.paths(1.0, 1.5)
    assert (path.start, path.end) == pytest.approx((1.0, 1.5))
    assert path.points[0][0] == pytest.approx(250 / PICTURE)
    assert trails.paths(0.0, 0.05) == []  # not a ball's width yet
    assert len(trails.paths(0.0, end)[0].points) == 60


@pytest.mark.parametrize("positions", [[440, 446, 453, 446] * 8, [453] + [440] * 30, [440] * 30 + [453]])
def test_stationary_stripe_has_no_trail_when_its_detected_centre_jumps(positions):
    trails = Trails(track_cue=True)
    for i, x in enumerate(positions):
        t = i / FPS
        trails.add(t, balls((100 + 5 * i, 150, 0.9), (x, 218, 0.3)))
        assert all(path.points[0, 1] == pytest.approx(150 / PICTURE) for path in trails.paths(0, t))
    (cue,) = trails.paths(0, t)
    assert cue.cue and len(cue.points) == len(positions)


def test_a_slow_roll_confirms_motion_across_several_frames():
    trails = Trails()
    end = play(trails, [balls((200 + i, 218, 0.2)) for i in range(20)])
    assert trails.paths(0, 10 / FPS) == []
    (path,) = trails.paths(0, end)
    assert len(path.points) == 20


def test_a_short_roll_gets_a_trail_when_it_slows_to_a_stop():
    trails = Trails()
    positions = [200] * 10 + [203, 206, 208, 210, 211, 212, 213] + [213] * 20
    end = play(trails, [balls((x, 218, 0.3)) for x in positions])
    assert trails.paths(0, 14 / FPS) == []
    assert trails.paths(0, 16 / FPS)
    (path,) = trails.paths(0, end)
    assert path.points[:, 0] == pytest.approx(np.array(positions) / PICTURE)


def test_stationary_stripe_has_no_trail_when_its_detected_centre_cycles_in_two_dimensions():
    trails = Trails(track_cue=True)
    centres = [(440, 218), (448, 218), (450, 226), (442, 229)]
    for i, (x, y) in enumerate(centres * 8):
        t = i / FPS
        trails.add(t, balls((x, y, 0.3)))
        assert trails.paths(0, t) == []


def test_a_ball_hidden_for_a_moment_keeps_its_trail():
    trails = Trails()
    frames = [balls((100 + 5 * i, 200, 0.85), (300, 300, 0.2)) for i in range(60)]
    for i in range(20, 29):  # under an arm for 0.3 s
        frames[i] = balls((300, 300, 0.2))
    play(trails, frames)
    (path,) = trails.paths(0.0, 2.0)
    assert path.cue and len(path.points) == 51


def test_pieces_of_the_cue_balls_track_are_all_white():
    # Lost for longer than a track lasts, the cue ball leaves two tracks: both are its.
    trails = Trails()
    frames = [balls((100 + 5 * i, 200, 0.85 - 0.05 * (i >= 40)), (300, 100 + 3 * i, 0.5)) for i in range(60)]
    for i in range(20, 40):
        frames[i] = balls((300, 100 + 3 * i, 0.5))
    play(trails, frames)
    paths = trails.paths(0.0, 2.0)
    assert sorted(len(p.points) for p in paths if p.cue) == [20, 20]
    assert [len(p.points) for p in paths if not p.cue] == [60]  # a pink, rolling all the while


def test_the_cue_ball_stays_the_same_in_every_picture_of_a_replay():
    # The cue ball rolls from the start, then is lost under an arm for 0.6 s and shows again (a second piece
    # of its track). At 1.2 s it hits a pale ball that looks a little whiter (a yellow under a bright lamp).
    # Chosen on each picture's part of the clip by whiteness alone, the cue ball's trail turned orange once
    # the pale ball rolled (#44).
    trails = Trails()
    frames = []
    for i in range(66):
        t = i / FPS
        found = [(400 + 5 * max(0, i - 36), 300, 0.9)]  # the pale ball, hit at 1.2 s
        if not 0.6 <= t < 1.2:
            found.append((100 + 5 * i, 100, 0.85))  # the cue ball
        frames.append(balls(*found))
    end = play(trails, frames)
    whole = trails.paths(0.0, end, whole=end)
    cue = {p.track for p in whole if p.cue}
    assert len(cue) == 2 and not any(p.cue for p in whole if p.points[0][1] == pytest.approx(300 / PICTURE))
    for i in range(10, 66):
        shown = trails.paths(0.0, i / FPS, whole=end)
        assert all(p.cue == (p.track in cue) for p in shown)


def test_the_cue_ball_is_decided_once_per_replay(monkeypatch):
    import trails as trails_module

    trails = Trails()
    end = play(trails, [balls((100 + 5 * i, 100, 0.9), (400, 300, 0.5)) for i in range(30)])
    calls = []
    real = trails_module.mark_cue_ball
    monkeypatch.setattr(trails_module, "mark_cue_ball", lambda *a: calls.append(1) or real(*a))
    for i in range(10, 29):
        assert [p.cue for p in trails.paths(0.0, i / FPS, whole=end)] == [True]
    assert len(calls) == 1


def test_a_new_track_never_gets_the_number_of_an_old_one():
    trails = Trails(keep=0.5)
    for i in range(60):  # a ball on a new spot every 0.2 s: its old tracks are dropped and new ones made
        trails.add(i / FPS, balls((100 + 200 * (i // 6), 100, 0.9)))
    numbers = [track.number for track in trails._tracks]
    assert len(set(numbers)) == len(numbers) and min(numbers) > 1


def test_the_cue_ball_is_the_white_ball_that_rolled_first():
    first = Path(np.zeros((2, 2)), 0.0, 2.0, 0.8, rolled=0.1, track=1)
    hit = Path(np.zeros((2, 2)), 0.0, 2.0, 0.85, rolled=1.2, track=2)
    assert [p.cue for p in mark_cue_ball([first, hit], on_table=0.85)] == [False, True]
    assert mark_cue_ball([first, hit], on_table=0.85)[-1].track == 1
    pale = Path(np.zeros((2, 2)), 0.0, 2.0, 0.3, rolled=0.0, track=3)  # rolled first, but not white
    assert mark_cue_ball([pale, hit], on_table=0.85)[-1].track == 2


def test_no_white_trail_without_a_white_ball():
    trails = Trails()
    play(trails, [balls((100 + 5 * i, 200, 0.2)) for i in range(30)])
    assert [p.cue for p in trails.paths(0.0, 1.0)] == [False]
    assert mark_cue_ball([]) == []


def test_tracks_are_kept_as_long_as_the_pictures():
    trails = Trails(keep=2.0)
    play(trails, [balls((100 + 5 * i, 200, 0.85)) for i in range(30)])  # rolls until 0.97 s
    play(trails, [balls((400, 300, 0.2))] * 45, start=1.0)  # until 2.47 s
    assert len(trails.paths(0.0, 10.0)) == 1
    play(trails, [balls((400, 300, 0.2))] * 30, start=2.5)  # until 3.47 s: the rolling ball is gone
    assert trails.paths(0.0, 10.0) == []


def test_trails_are_drawn_over_a_copy():
    trails = Trails()
    play(trails, [balls((100 + 5 * i, 200, 0.85), (100, 100 + 5 * i, 0.2)) for i in range(30)])
    frame = np.zeros((370 * 2, PICTURE * 2, 3), np.uint8)  # the camera's picture is twice the small one
    drawn = trails.draw(frame, trails.paths(0.0, 1.0))
    assert not frame.any()
    assert (drawn[400, 400] > 150).all()  # the cue ball's trail, white, at (200, 200) in the small picture
    assert drawn[200, 200].argmax() == 2 and drawn[200, 200][0] < 50  # the other's, orange
    assert tuple(drawn[0, 0]) == (0, 0, 0)
    assert CUE_COLOUR != OTHER_COLOUR
    assert trails.draw(frame, []) is frame


def test_the_replay_shows_the_trails_on_the_table_camera():
    shots = ShotReplay(clip=ClipSettings(before=1.0, after=0.5, longest=10.0))
    object_balls = [ball for ball in STILL_BALLS if ball[2] != WHITE]
    moving = 400 - 300 * (1 - np.linspace(0, 1, 3 * FPS + 1)[1:]) ** 2
    positions = [100] * FPS + moving.tolist() + [400] * (2 * FPS)
    pictures = [table([*object_balls, (x, 200, WHITE)]) for x in positions]
    for i, frame in enumerate(pictures):
        shots.on_frame(i / FPS, frame)
    shots.skip()  # the detector found the shot too, and its replay would play on (#39): replay a known clip
    shots.add(Shot(1.0, 4.0), now=6.0)  # replays 0.0 to 4.5
    picture = as_jpeg(table(STILL_BALLS))
    assert shots.moment(6.5) == (0.0, 0.5)
    assert shots.with_trails(picture, shots.moment(6.5)) is picture  # 0.5 s in: no ball has rolled yet
    drawn = decode(shots.with_trails(picture, shots.moment(10.0)))  # 4 s in: rolled to the end
    assert drawn[200, 250].min() > 200 > decode(picture)[200, 250].min()  # white along the way
    assert np.abs(drawn[120, 150].astype(int) - decode(picture)[120, 150]).max() < 20  # the red stayed put
    assert shots.with_trails(picture, None) is picture  # not a picture of the replay
    shots.skip()
    assert shots.moment(10.0) is None
    assert ShotReplay(trails=False).with_trails(picture, (0.0, 4.0)) is picture


def test_live_cue_track_survives_tint_and_brief_occlusion_and_drives_replay():
    trails = Trails(track_cue=True)
    other = (260, 100, 0.57)
    for i in range(3):
        assert trails.add(i / FPS, balls((100, 200, 0.89), other)) == (0 if i == 2 else None)
    other = (260, 100, 0.95)  # brighter than the established cue
    for i in range(3, 10):
        assert trails.add(i / FPS, balls(other, (100 + 5 * i, 200, 0.31))) == 1
    assert trails.add(10 / FPS, balls(other)) is None
    assert trails.add(11 / FPS, balls()) is None
    assert trails.add(12 / FPS, balls(other, (160, 200, 0.28))) == 1
    (path,) = trails.paths(0, 12 / FPS, whole=1)
    assert path.cue and path.points[-1, 0] == pytest.approx(160 / PICTURE)


def test_lost_cue_stays_unknown_until_a_clear_candidate_is_seen_repeatedly():
    trails = Trails(track_cue=True)
    bright_object = (250, 150, 0.70)
    for i in range(3):
        trails.add(i / FPS, balls((100, 200, 0.96), bright_object))
    for i in range(3, 32):
        assert trails.add(i / FPS, balls(bright_object)) is None
    for i in range(32, 35):
        assert trails.add(i / FPS, balls(bright_object, (400, 180, 0.85))) == (1 if i == 34 else None)


def test_two_equally_white_balls_do_not_seed_a_cue_track():
    trails = Trails(track_cue=True)
    for i in range(6):
        assert trails.add(i / FPS, balls((100, 200, 0.79), (250, 150, 0.83))) is None


def test_hidden_cue_can_return_after_an_ambiguous_frame():
    trails = Trails(track_cue=True)
    for i in range(3):
        trails.add(i / FPS, balls((100, 200, 0.89)))
    assert trails.add(3 / FPS, balls()) is None
    assert trails.add(4 / FPS, balls((85, 200, 0.40), (115, 200, 0.40))) is None
    assert trails.add(5 / FPS, balls((85, 200, 0.40))) == 0


def test_clear_cue_can_correct_an_initial_assignment_to_a_mostly_white_stripe():
    trails = Trails(track_cue=True)
    for i in range(9):
        frame = table([(180, 150, (45, 125, 190) if i < 6 else WHITE), (330, 195, WHITE)])
        cv2.line(frame, (325, 191), (335, 191), (15, 225, 230), 2)
        found = find_balls(frame, ShotSettings())
        cue = trails.add(i / FPS, found)
        if 2 <= i < 8:
            assert cue is not None and found.centres[cue][0] == pytest.approx(330, abs=1)
    assert cue is not None and found.centres[cue][0] == pytest.approx(180, abs=1)


def test_identification_after_a_clip_cannot_change_its_trail_colour():
    trails = Trails(track_cue=True)
    for i in range(5):
        trails.add(i / FPS, balls((100 + 6 * i, 200, 0.40)))
    assert [p.cue for p in trails.paths(0, 4 / FPS, whole=0.2)] == [False]
    for i in range(7, 10):
        trails.add(i / FPS, balls((124, 200, 0.90)))
    assert [p.cue for p in trails.paths(0, 4 / FPS, whole=0.2)] == [False]
    assert [p.cue for p in trails.paths(0, 4 / FPS)] == [True]


def test_playing_clip_keeps_its_cue_colours_when_live_identity_changes():
    shots = ShotReplay(clip=ClipSettings(before=0))
    for i in range(5):
        shots.trails.add(i / FPS, balls((100 + 6 * i, 200, 0.40)))
    clip = shots.add(Shot(0, 0.15), now=0.15)
    picture = np.zeros((300, PICTURE, 3), np.uint8)
    moment = (0, 4 / FPS)
    first = shots.with_trails(picture, moment)
    assert first[200, 115, 2] > 100  # an orange trail was drawn
    for i in range(5, 8):
        shots.trails.add(i / FPS, balls((124, 200, 0.90)))
    assert [p.cue for p in shots.trails.paths(*moment, whole=clip.end)] == [True]
    np.testing.assert_array_equal(shots.with_trails(picture, moment), first)


@pytest.mark.parametrize("track_cue", [False, True])
def test_at_a_collision_each_ball_keeps_its_own_track(track_cue):
    # A stun shot: the cue ball runs into the red and stops on the spot next to it; the red rolls on. While
    # they touch, neither is found.
    trails = Trails(track_cue=track_cue)
    frames = [balls((100 + 18 * i, 200, 0.85), (300, 200, 0.15)) for i in range(10)]
    frames.append(balls())
    frames += [balls((288, 200, 0.85), (300 + 18 * (i - 10), 200, 0.15)) for i in range(11, 21)]
    end = play(trails, frames)
    red, cue = trails.paths(0.0, end)
    assert cue.cue and not red.cue
    assert cue.points[0][0] == pytest.approx(100 / PICTURE) and cue.points[-1][0] == pytest.approx(
        288 / PICTURE
    )
    assert red.points[0][0] == pytest.approx(300 / PICTURE) and red.points[-1][0] == pytest.approx(
        480 / PICTURE
    )


@pytest.mark.parametrize(
    ("target", "stripe", "reemerged", "next_position"),
    [
        ((170, 180), (174, 196), (157, 181), (156, 182)),
        ((168, 173), (182, 204), (172, 199), (179, 207)),
    ],
)
def test_missing_collision_frames_do_not_transfer_the_incoming_track(
    target, stripe, reemerged, next_position
):
    trails = Trails(track_cue=True)
    stationary_stripe = (*stripe, 0.65)
    frames = [balls((x, 180, 0.9), (*target, 0.2), stationary_stripe) for x in (80, 100, 120, 140)]
    play(trails, frames)
    incoming = trails._cue_track
    assert incoming is not None
    stripe_track = trails._tracks[2]
    for frame in (4, 5):
        assert trails.add(frame / FPS, balls(stationary_stripe)) is None

    assert trails.add(6 / FPS, balls(stationary_stripe, (*reemerged, 0.82))) == 1
    assert trails.add(7 / FPS, balls(stationary_stripe, (*next_position, 0.82))) == 1
    assert trails._cue_track is incoming
    assert incoming.points[-2] == pytest.approx(np.array(reemerged) / PICTURE)
    assert incoming.points[-1] == pytest.approx(np.array(next_position) / PICTURE)
    assert incoming.times == pytest.approx(np.array([0, 1, 2, 3, 6, 7]) / FPS)
    assert np.allclose(stripe_track.points, np.array(stripe) / PICTURE)


def test_a_hidden_ball_is_not_joined_to_another_ball_far_from_its_way():
    # The cue ball rolls under an arm for 0.33 s; meanwhile another ball shows up from under it, off to the
    # side. The cue ball's track waits for the cue ball instead of jumping to it.
    trails = Trails()
    frames = []
    for i in range(26):
        found = [] if 6 <= i < 16 else [(100 + 18 * i, 200, 0.85)]
        if i >= 13:
            found.append((150, 330, 0.85))
        frames.append(balls(*found))
    end = play(trails, frames)
    (path,) = trails.paths(0.0, end)  # the other ball stayed put
    assert path.cue and len(path.points) == 16
    assert np.allclose(path.points[:, 1], 200 / PICTURE)


def test_competing_tracks_use_both_plausible_sightings():
    trails = Trails()
    play(trails, [balls((100, 200, 0.3), (120, 200, 0.3))] * 4)
    left, right = trails._tracks
    trails.add(4 / FPS, balls((109, 200, 0.3), (87, 200, 0.3)))
    assert len(trails._tracks) == 2
    assert np.array([left.points[-1], right.points[-1]]) * PICTURE == pytest.approx(
        np.array([[87, 200], [109, 200]])
    )


def test_pigment_distinguishes_two_equally_white_balls():
    trails = Trails()
    first = balls((100, 200, 0.3), (120, 200, 0.3))
    pigments = np.array([[0, 0, 1], [1, 0, 0]])
    play(trails, [replace(first, pigments=pigments)] * 4)
    red, blue = trails._tracks
    crossing = balls((103, 190, 0.3), (117, 210, 0.3))
    trails.add(4 / FPS, replace(crossing, pigments=pigments[::-1]))
    assert np.array([red.points[-1], blue.points[-1]]) * PICTURE == pytest.approx(
        np.array([[117, 210], [103, 190]])
    )


def test_a_streak_observation_supersedes_round_hits_from_the_same_blob():
    trails = Trails(track_cue=True)
    play(trails, [balls((100, 200, 0.9))] * 4)
    moving = with_streaks(balls((134, 200, 0.9), (144, 200, 0.9)), (139, 200, 1, 0))
    assert trails.add(4 / FPS, replace(moving, blurred=frozenset({0, 1}))) is None
    (cue,) = trails._tracks
    assert cue.points[-1] == pytest.approx((139 / PICTURE, 200 / PICTURE))


def test_positions_are_kept_only_as_long_as_the_pictures():
    trails = Trails(keep=2.0)
    play(trails, [balls((400, 300, 0.2))] * 150 + [balls((400, 300, 0.8))] * 150)  # 10 s, still
    (track,) = trails._tracks
    assert len(track.times) == 61 and track.whiteness == pytest.approx(0.8)


def test_a_stripe_is_not_the_cue_ball_when_the_white_one_is_on_the_table():
    # The cue ball is not found while it rolls (blurred); a mostly white stripe rolls too.
    trails = Trails()
    play(trails, [balls((420, 100, 0.9), (100 + 5 * i, 200, 0.55)) for i in range(30)])
    assert [p.cue for p in trails.paths(0.0, 1.0)] == [False]


def test_a_fast_ball_gets_its_trail_from_the_first_frame():
    # A break: the cue ball rolls 5 ball widths a frame (8.5 m/s), further than a ball seen once could have
    # rolled at the old speed limit.
    trails = Trails()
    end = play(trails, [balls((50 + 60 * i, 200, 0.85)) for i in range(8)])
    (path,) = trails.paths(0.0, end)
    assert path.cue and len(path.points) == 8


def test_a_fast_first_step_at_fifteen_fps_keeps_the_original_track():
    trails = Trails()
    for frame, x in enumerate((50, 170, 290, 410)):
        trails.add(frame / 15, balls((x, 200, 0.85)))
    (path,) = trails.paths(0, 0.2)
    assert path.points[:, 0] * PICTURE == pytest.approx([50, 170, 290, 410])


def test_without_a_limit_on_the_pictures_all_positions_are_kept():
    trails = Trails(keep=None)
    play(trails, [balls((400, 300, 0.2))] * 300)  # 10 s
    (track,) = trails._tracks
    assert len(track.times) == 300
    assert ShotReplay(history=None).trails.keep is None


def test_a_failure_in_the_trails_does_not_stop_the_shots(monkeypatch):
    t = FakeTime()
    source = TestPatternSource(320, 180, 15, t.clock, t.sleep, first=1.0, period=20.0)
    shots = ShotReplay(ShotDetector(ShotSettings(still=1.0)), clock=t.clock)

    def broken(t: float, found: Balls) -> None:
        raise RuntimeError("broken")

    monkeypatch.setattr(shots.trails, "add", broken)
    while t.now < 6.0:  # the ball rolls for 2.5 s; 1 s after it stops the shot is over
        shots.on_frame(t.now, source.read())
    assert shots.status(t.now)["shots"] == 1


def test_a_ball_blurred_while_it_rolls_fast_keeps_its_trail():
    # A firm shot (#40): the cue ball lies still, is hit, rolls 40 px (3.3 ball widths) a frame, blurred
    # into a streak, then slows down and is round again. The red stays put.
    trails = Trails()
    red = (400, 300, 0.15)
    frames = [balls((100, 200, 0.85), red) for _ in range(10)]
    frames += [with_streaks(balls(red), (100 + 40 * (i - 9), 200, 1.0, 0.0)) for i in range(10, 18)]
    frames += [balls((420 + 10 * (i - 17), 200, 0.85), red) for i in range(18, 30)]
    end = play(trails, frames)
    (path,) = trails.paths(0.0, end)
    assert path.cue and len(path.points) == 30  # one track, from where it lay, with every frame
    assert path.points[0] == pytest.approx([100 / PICTURE, 200 / PICTURE])
    assert path.points[10] == pytest.approx([140 / PICTURE, 200 / PICTURE])  # its first streak
    assert path.whiteness == pytest.approx(0.85)  # the streaks' colour does not count


def test_a_streak_goes_on_only_with_a_ball_lost_on_its_line():
    trails = Trails()
    frames = [balls((100, 200, 0.85)) for _ in range(10)]
    frames.append(with_streaks(balls(), (100, 240, 1.0, 0.0)))  # 40 px below it, running across its way
    play(trails, frames)
    assert len(trails._tracks) == 2
