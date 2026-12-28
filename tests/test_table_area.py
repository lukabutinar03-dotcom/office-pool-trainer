import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from layout import table_layout
from options import table_camera_key
from shots import ShotSettings, differs, find_balls
from table_area import LEARN_SECONDS, LEARN_STEP, TableArea, TableLearner, TableLock
from test_shots import BLUE, BOTTOM, FLOOR, LEFT, RED, RIGHT, STILL_BALLS, TOP, WHITE, H, W, table
from web import parse_args

CAMERA = "crop=(460, 290, 1040, 740) straighten=1.0"


def learn(lock: TableLock, frames, start: float = 0.0, step: float = LEARN_STEP):
    """Feed `frames` one every `step` seconds; the table once learnt, else None."""
    area = None
    for i, frame in enumerate(frames):
        area = lock.update(start + i * step, frame)
    return area


def samples(n: int = round(LEARN_SECONDS / LEARN_STEP), **extra) -> list[np.ndarray]:
    return [table(STILL_BALLS, **extra) for _ in range(n)]


def near_the_cushions(box) -> bool:
    x, y, w, h = box
    # The cushions are near enough the cloth's colour to count, so the table reaches over them (8 px).
    return all(abs(a - b) <= 10 for a, b in ((x, LEFT), (y, TOP), (x + w, RIGHT), (y + h, BOTTOM)))


def test_the_table_is_learnt_from_ten_seconds_of_pictures():
    lock = TableLock(ShotSettings())
    assert learn(lock, samples()[:-1]) is None  # one picture short
    area = lock.update(LEARN_SECONDS, table(STILL_BALLS))
    assert area is not None and near_the_cushions(area.box)
    assert area.size == (W, H)
    assert area.mask[200, 260] == 255 and area.mask[5, 5] == 0


def test_the_dark_line_along_a_cushion_is_not_on_the_playing_surface():
    # At the table the line where the cloth meets the bottom cushion is too dark for cloth, and cut a slit
    # along the cushion from the bottom-left pocket into the table learnt. The playing surface ends at it,
    # with a straight side all along.
    frames = samples()
    for frame in frames:
        cv2.line(frame, (LEFT - 4, BOTTOM - 1), (250, BOTTOM - 1), (60, 40, 10), 2)
    area = learn(TableLock(ShotSettings()), frames)
    assert area is not None and area.surface and len(area.outline) == 4
    xs = range(LEFT + 25, RIGHT - 25, 10)  # past the corner pockets
    assert all(area.mask[BOTTOM - 1, x] == 0 for x in xs)  # the line is off the surface all along the side
    assert all(area.mask[BOTTOM - 4, x] == 255 for x in xs if abs(x - W // 2) > 20)  # the cloth by it is on


def test_the_table_is_four_straight_sides_whatever_notches_its_edge_has():
    # As at the table: a lamp's reflection and dark spots on the cushions make notches in the cloth's edge,
    # and the camera hangs a little turned.
    frames = samples()
    for frame in frames:
        for x, y in ((LEFT - 6, 90), (LEFT - 4, 120), (RIGHT + 5, 60), (180, TOP - 6), (400, BOTTOM + 5)):
            cv2.circle(frame, (x, y), 4, (20, 20, 20), -1)
    turn = cv2.getRotationMatrix2D((W / 2, H / 2), 1.5, 1.0)
    frames = [cv2.warpAffine(f, turn, (W, H), borderValue=FLOOR) for f in frames]
    area = learn(TableLock(ShotSettings()), frames)
    assert area is not None and len(area.outline) == 4
    # The playing surface: a rectangle inside the cushions (darker than the cloth), turned the same way.
    edge = np.array([[LEFT, TOP], [RIGHT, TOP], [RIGHT, BOTTOM], [LEFT, BOTTOM]])
    expected = cv2.transform(edge.reshape(-1, 1, 2).astype(np.float32), turn).reshape(4, 2)
    assert np.abs(area.outline.reshape(4, 2) - expected).max() <= 2.5


def test_the_pockets_are_cut_out_of_the_locked_table():
    area = learn(TableLock(ShotSettings()), samples())
    x0, y0, w, h = area.box
    x1, y1, mid = x0 + w - 1, y0 + h - 1, x0 + w // 2
    assert len(area.outline) == 4  # a rectangle: the corners are not cut off, the pockets are round holes
    for x, y in ((x0 + 3, y0 + 3), (x1 - 3, y0 + 3), (x1 - 3, y1 - 3), (x0 + 3, y1 - 3)):
        assert area.mask[y, x] == 0  # the corner pockets' mouths
    assert area.mask[y0 + 3, x0 + 18] == 255 and area.mask[y0 + 18, x0 + 3] == 255  # past them
    assert area.mask[y0 + 3, mid] == 0 and area.mask[y1 - 3, mid] == 0  # the middle pockets
    assert area.mask[(y0 + y1) // 2, x0 + 2] == 255  # the cushion between the corners is not cut


def test_balls_against_the_cushions_are_found_on_the_playing_surface():
    # As at the table: the cushions' faces and the dark line under their noses stand out from the cloth, and
    # balls lying against them joined them into strips that were thrown out (#48).
    def with_noses(balls=()):
        frame = table(balls)
        cv2.rectangle(frame, (LEFT, TOP), (RIGHT, BOTTOM), (110, 70, 20), 1)  # the line under the noses
        return frame

    against = [
        (LEFT + 7, 150, RED),
        (LEFT + 7, BOTTOM - 22, WHITE),  # by a corner pocket's mouth (the test camera's ball rolls there)
        (RIGHT - 7, 220, (40, 200, 230)),
        (180, TOP + 7, WHITE),
        (330, BOTTOM - 7, RED),
    ]
    area = learn(TableLock(ShotSettings()), [with_noses() for _ in range(20)])
    assert area is not None and area.surface
    found = find_balls(with_noses([*STILL_BALLS, *against]), ShotSettings(), area)
    expected = sorted((x, y) for x, y, _ in [*STILL_BALLS, *against])
    assert sorted((round(x), round(y)) for x, y in found.centres) == expected
    assert len(find_balls(with_noses(), ShotSettings(), area)) == 0  # the noses alone are no balls


def test_pictures_closer_together_than_the_step_are_not_counted_twice():
    learner = TableLearner(ShotSettings())
    frames = [table() for _ in range(300)]  # 10 s at 30 fps: only every 15th is taken
    learnt = [learner.add(i / 30, f) for i, f in enumerate(frames)]
    assert all(a is None for a in learnt[:-15])
    assert sum(a is not None for a in learnt) == 1


def test_something_blue_against_the_rail_for_a_while_does_not_join_the_table():
    # Someone in jeans leans on the rail for 4 of the 10 seconds.
    frames = samples(8, jeans=260) + samples(12)
    area = learn(TableLock(ShotSettings()), frames)
    assert area is not None and near_the_cushions(area.box)


def test_the_locked_table_does_not_move():
    lock = TableLock(ShotSettings())
    area = learn(lock, samples())
    later = [table(STILL_BALLS, jeans=260) for _ in range(40)]  # 20 s of blue jeans against the rail
    assert all(lock.update(LEARN_SECONDS + i * LEARN_STEP, f) is area for i, f in enumerate(later))


def test_no_table_is_learnt_from_a_dark_picture():
    dark = [np.full((H, W, 3), FLOOR, np.uint8) for _ in range(20)]  # one colour all over: no table
    lock = TableLock(ShotSettings())
    assert learn(lock, dark) is None and lock.area is None
    assert learn(lock, samples(), start=20.0) is not None  # and it keeps looking


def test_the_table_is_saved_and_loaded_on_the_next_start(tmp_path):
    path = tmp_path / "table.json"
    first = TableLock(ShotSettings(), path, CAMERA)
    area = learn(first, samples())
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["camera"] == CAMERA and saved["size"] == [W, H]
    again = TableLock(ShotSettings(), path, CAMERA)
    assert again.area is not None and again.area.box == area.box
    assert again.update(0.0, table()) is again.area  # locked from the first picture
    assert np.array_equal(again.area.mask, area.mask)


def test_the_table_is_learnt_again_when_the_camera_options_change(tmp_path):
    path = tmp_path / "table.json"
    learn(TableLock(ShotSettings(), path, CAMERA), samples())
    other = TableLock(ShotSettings(), path, "crop=(400, 290, 1100, 740) straighten=1.0")
    assert other.area is None
    assert learn(other, samples()) is not None
    assert json.loads(path.read_text(encoding="utf-8"))["camera"] == other.camera


def test_a_damaged_file_is_learnt_again(tmp_path):
    path = tmp_path / "table.json"
    path.write_text("{not json", encoding="utf-8")
    lock = TableLock(ShotSettings(), path, CAMERA)
    assert lock.area is None
    assert learn(lock, samples()) is not None
    assert TableLock(ShotSettings(), path, CAMERA).area is not None


def test_a_picture_of_another_size_is_learnt_again():
    lock = TableLock(ShotSettings())
    learn(lock, samples())
    smaller = [cv2.resize(f, (W, H - 40)) for f in samples()]
    assert lock.update(100.0, smaller[0]) is None  # not this table any more
    area = learn(lock, smaller[1:] + smaller[:1], start=101.0)
    assert area is not None and area.size == (W, H - 40)


def test_the_virtual_table_draws_the_locked_table():
    area = TableArea.of_frame(cv2.cvtColor(table(), cv2.COLOR_BGR2HSV), ShotSettings())
    frame = table(STILL_BALLS, jeans=260)
    loose = table_layout(frame, ShotSettings())
    steady = table_layout(frame, ShotSettings(), table=area)
    assert not loose["locked"] and steady["locked"]
    assert loose["cloth"]["box"][3] > steady["cloth"]["box"][3]  # the jeans joined the table taken alone
    assert steady["cloth"]["box"] == list(area.box)
    assert sorted((round(b["x"]), round(b["y"])) for b in steady["balls"]) == [
        (150, 120),
        (350, 250),
        (420, 100),
    ]


def test_the_camera_key_changes_with_the_options_that_shape_the_picture():
    base = table_camera_key(parse_args(["--crop", "460,290,1040,740", "--straighten"]))
    assert base == table_camera_key(
        parse_args(["--crop", "460,290,1040,740", "--straighten", "--port", "8001"])
    )
    assert base != table_camera_key(parse_args(["--crop", "460,290,1000,740", "--straighten"]))
    assert base != table_camera_key(parse_args(["--crop", "460,290,1040,740"]))
    assert base != table_camera_key(parse_args(["--crop", "460,290,1040,740", "--straighten", "--tilt", "2"]))
    assert base != table_camera_key(
        parse_args(["--crop", "460,290,1040,740", "--straighten", "--table-output-width", "1600"])
    )


def test_camera_calibration_distinguishes_sources_without_storing_the_address():
    base = table_camera_key(parse_args(["--camera", "0"]))
    for source in ("1", "test", "clip.mp4", "http://camera.example.org/live"):
        key = table_camera_key(parse_args(["--camera", source]))
        assert key != base
        if len(source) > 4:
            assert source not in key


def test_the_empty_tables_picture_is_saved_next_to_the_table_and_loaded_with_it(tmp_path):
    path = tmp_path / "table.json"
    area = learn(TableLock(ShotSettings(), path, CAMERA), samples())
    assert area.search is not None
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["empty"] == "table-empty.png" and len(saved["cloth"]) == 4
    assert (tmp_path / "table-empty.png").exists()
    again = TableLock(ShotSettings(), path, CAMERA).area
    assert again is not None and np.array_equal(again.search, area.search)
    assert np.abs(again.empty.astype(int) - area.empty.astype(int)).max() == 0  # PNG keeps it exactly


def test_a_table_saved_without_the_empty_tables_picture_is_learnt_again(tmp_path):
    # As table.json was saved before #55.
    path = tmp_path / "table.json"
    learn(TableLock(ShotSettings(), path, CAMERA), samples())
    (tmp_path / "table-empty.png").unlink()
    assert TableLock(ShotSettings(), path, CAMERA).area is None
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["empty"], data["cloth"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert TableLock(ShotSettings(), path, CAMERA).area is None


def test_find_shots_can_read_the_table_the_app_saved_whatever_its_camera(tmp_path):
    path = tmp_path / "table.json"
    area = learn(TableLock(ShotSettings(), path, CAMERA), samples())
    lock = TableLock.from_file(ShotSettings(), path)
    assert lock.area is not None and lock.area.box == area.box
    assert lock.path is None  # never saved over


def test_balls_left_on_the_cloth_while_learning_are_not_in_the_empty_tables_picture():
    area = learn(TableLock(ShotSettings()), samples())  # the three still balls lay there all along
    found = find_balls(table(STILL_BALLS), ShotSettings(), area)
    assert sorted((round(x), round(y)) for x, y in found.centres) == sorted((x, y) for x, y, _ in STILL_BALLS)


def empty_table() -> TableArea:
    area = learn(TableLock(ShotSettings()), [table() for _ in range(20)])
    assert area is not None and area.search is not None
    return area


def test_a_ball_against_a_cushion_is_found_whole_over_the_cushions_face():
    # The camera sees a ball against a cushion from above, so it shows over the cushion's face (#55). On the
    # playing surface alone only its inner sliver was found, dark and coming and going with the light.
    area = empty_table()
    found = find_balls(table([(LEFT - 2, 150, WHITE), (300, BOTTOM + 2, WHITE)]), ShotSettings(), area)
    assert sorted((round(x), round(y)) for x, y in found.centres) == [(LEFT - 2, 150), (300, BOTTOM + 2)]
    assert all(w > 0.8 for w in found.whiteness)  # white all over, not a shadowed sliver
    assert 11 <= found.width <= 13


def test_the_cushions_and_pockets_do_not_differ_from_the_empty_table():
    def with_noses(balls=()):
        frame = table(balls)
        cv2.rectangle(frame, (LEFT, TOP), (RIGHT, BOTTOM), (110, 70, 20), 1)  # the line under the noses
        return frame

    area = learn(TableLock(ShotSettings()), [with_noses() for _ in range(20)])
    assert len(find_balls(with_noses(), ShotSettings(), area)) == 0
    by_the_pockets = [(LEFT + 4, TOP + 4, WHITE), (W // 2, BOTTOM + 2, RED), (RIGHT - 3, BOTTOM - 3, WHITE)]
    found = find_balls(with_noses(by_the_pockets), ShotSettings(), area)
    assert sorted((round(x), round(y)) for x, y in found.centres) == sorted(
        (x, y) for x, y, _ in by_the_pockets
    )


def test_a_hand_or_chalk_on_the_rail_is_not_a_ball():
    area = empty_table()
    frame = table(STILL_BALLS)
    cv2.circle(frame, (200, TOP - 16), 6, (120, 150, 210), -1)  # ball-sized, out on the rail
    cv2.circle(frame, (RIGHT + 18, 200), 6, (200, 120, 60), -1)
    found = find_balls(frame, ShotSettings(), area)
    assert sorted((round(x), round(y)) for x, y in found.centres) == sorted((x, y) for x, y, _ in STILL_BALLS)


def test_touching_balls_are_found_apart():
    area = empty_table()
    frame = table([*STILL_BALLS, (200, 200, RED), (212, 200, WHITE), (300, 100, WHITE), (300, 112, RED)])
    found = sorted((round(x), round(y)) for x, y in find_balls(frame, ShotSettings(), area).centres)
    assert len(found) == 7
    for x, y in ((200, 200), (212, 200), (300, 100), (300, 112)):
        assert min(np.hypot(x - fx, y - fy) for fx, fy in found) <= 1.5


def test_touching_balls_are_found_without_another_ball_for_scale():
    frame = table([(200, 200, RED), (212, 200, WHITE)])
    found = find_balls(frame, ShotSettings(), empty_table())
    assert len(found) == 2
    np.testing.assert_allclose(sorted(found.centres.tolist()), [(200, 200), (212, 200)], atol=1.5)


@pytest.mark.parametrize(
    ("diameter", "angle", "cue", "minimum"),
    [(12, 0, [], 15), (12, 0, [(350, 250, WHITE)], 16), (13, 30, [(350, 250, WHITE)], 13)],
)
def test_tight_break_rack_finds_individual_balls(diameter, angle, cue, minimum):
    colours = [RED, WHITE, BLUE, (30, 195, 245), (40, 30, 40)]
    rack = []
    for row in range(5):
        for column in range(row + 1):
            x = round(220 + (column - row / 2) * diameter)
            y = round(105 + row * diameter * np.sqrt(3) / 2)
            rack.append((x, y, colours[len(rack) % len(colours)]))
    frame = table([*rack, *cue])
    for x, y, _ in rack[8:]:
        cv2.ellipse(frame, (x, y), (4, 2), 30, 0, 360, WHITE, -1, cv2.LINE_AA)
    expected_rack = np.array([(x, y) for x, y, _ in rack], dtype=float)
    if angle:
        # Resampling also blurs some of the boundaries between balls.
        turn = cv2.getRotationMatrix2D((220, 125), angle, 1)
        region = np.s_[66:192, 164:277]
        frame[region] = cv2.warpAffine(frame, turn, (W, H))[region]
        expected_rack = cv2.transform(expected_rack[None], turn)[0]

    found = find_balls(frame, ShotSettings(), empty_table())

    assert minimum <= len(found) <= 15 + len(cue)
    expected = np.concatenate((expected_rack, np.array([(x, y) for x, y, _ in cue]).reshape(-1, 2)))
    distances = np.linalg.norm(expected[:, None] - found.centres, axis=-1)
    assert (distances.min(axis=0) < 2.5).all()
    assert (distances.min(axis=1) < 2.5).sum() == len(found)


def test_a_solid_object_the_size_of_a_break_rack_is_not_split_into_balls():
    frame = table(STILL_BALLS)
    cv2.fillConvexPoly(frame, np.array([(220, 100), (190, 155), (250, 155)]), (50, 90, 160))

    found = find_balls(frame, ShotSettings(), empty_table())

    np.testing.assert_allclose(
        sorted(found.centres.tolist()), sorted((x, y) for x, y, _ in STILL_BALLS), atol=1
    )


def test_round_markings_on_a_solid_object_are_not_balls():
    frame = table()
    cv2.rectangle(frame, (170, 170), (199, 199), (20, 20, 20), -1)
    for row in range(3):
        for column in range(3):
            cv2.circle(frame, (175 + 10 * column, 175 + 10 * row), 4, (30, 30, 30), -1)

    assert len(find_balls(frame, ShotSettings(), empty_table())) == 0


def test_a_lighter_or_darker_picture_is_no_balls():
    # The camera's exposure changes with someone standing at the table, or the light through the window.
    area = empty_table()
    for gain in (0.85, 1.15):
        frame = np.clip(table(STILL_BALLS).astype(np.float32) * gain, 0, 255).astype(np.uint8)
        assert len(find_balls(frame, ShotSettings(), area)) == 3


def test_smooth_changes_in_light_and_colour_leave_the_balls_visible():
    settings = ShotSettings()
    area = empty_table()
    gradient = np.linspace(1, 0, W, dtype=np.float32)[None, :, None]
    daylight = gradient * np.array([24, 0, 46], dtype=np.float32)

    def relight(frame):
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB).astype(np.float32)
        return cv2.cvtColor(np.clip(lab + daylight, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)

    changed = differs(relight(table()), area, settings)
    assert changed is not None
    assert not changed[TOP + 20 : BOTTOM - 20, LEFT + 20 : RIGHT - 20].any()

    found = find_balls(relight(table(STILL_BALLS)), settings, area)
    assert sorted((round(x), round(y)) for x, y in found.centres) == sorted((x, y) for x, y, _ in STILL_BALLS)


FRAMES = Path(__file__).parent / "frames"  # pictures from the office table's camera, at the small size


def test_bright_patch_outside_a_pocket_does_not_count_as_a_ball():
    surface = np.array([(LEFT, TOP), (RIGHT, TOP), (RIGHT, BOTTOM), (LEFT, BOTTOM)])
    cloth = surface + np.array([(-8, -8), (8, -8), (8, 8), (-8, 8)])
    reflection = (LEFT - 4, BOTTOM - 10)
    empty = table()
    cv2.circle(empty, reflection, 5, (58, 12, 0), -1)
    area = TableArea(surface, (W, H), [(LEFT, BOTTOM, 17)], True, cloth, empty)

    frame = empty.copy()
    cv2.circle(frame, reflection, 5, (172, 168, 26), -1)
    assert len(find_balls(frame, ShotSettings(), area)) == 0


def test_small_reflection_changes_inside_pockets_do_not_count_as_balls():
    surface = np.array([(LEFT, TOP), (RIGHT, TOP), (RIGHT, BOTTOM), (LEFT, BOTTOM)])
    cloth = surface + np.array([(-8, -8), (8, -8), (8, 8), (-8, 8)])
    middle, corner = (W // 2, TOP + 1), (RIGHT - 5, TOP + 1)
    pocket_shapes = [(W // 2, TOP, 16), (RIGHT, TOP, 17)]
    empty = table()
    for x, y, radius in pocket_shapes:
        cv2.circle(empty, (x, y), radius, (4, 4, 4), -1)
    cv2.circle(empty, corner, 4, (45, 70, 180), -1)
    area = TableArea(surface, (W, H), pocket_shapes, True, cloth, empty)

    frame = empty.copy()
    cv2.circle(frame, middle, 5, (9, 18, 167), -1)  # a reflection appears
    cv2.circle(frame, corner, 4, (4, 4, 4), -1)  # a reflection disappears
    cv2.circle(frame, (120, 90), 6, WHITE, -1)
    found = find_balls(frame, ShotSettings(), area)
    np.testing.assert_allclose(found.centres, [(120, 90)], atol=1)

    # A full-sized ball remains detectable even when its image lies within the pocket circle.
    occupied = frame.copy()
    cv2.circle(occupied, middle, 7, RED, -1)
    found = find_balls(occupied, ShotSettings(), area)
    np.testing.assert_allclose(sorted(found.centres.tolist()), [(120, 90), middle], atol=1)

    # A smaller silhouette that reaches onto the cloth still counts at the pocket rim.
    rim = (W // 2, TOP + 16)
    cv2.circle(frame, rim, 5, WHITE, -1)
    found = find_balls(frame, ShotSettings(), area)
    np.testing.assert_allclose(sorted(found.centres.tolist()), [(120, 90), rim], atol=1)

    # A ball at the rim can touch the reflection and be split from the same foreground blob.
    touching = (W // 2, TOP + 12)
    frame = empty.copy()
    cv2.circle(frame, (120, 90), 8, WHITE, -1)
    cv2.circle(frame, middle, 5, RED, -1)
    cv2.circle(frame, touching, 6, WHITE, -1)
    found = find_balls(frame, ShotSettings(), area)
    np.testing.assert_allclose(sorted(found.centres.tolist()), [(120, 90), touching], atol=1)

    # A short streak inside the pocket can still extend a replay trail.
    frame = empty.copy()
    cv2.circle(frame, (120, 90), 6, WHITE, -1)
    cv2.rectangle(frame, (W // 2 - 6, TOP), (W // 2 + 7, TOP + 5), RED, -1)
    found = find_balls(frame, ShotSettings(), area)
    np.testing.assert_allclose(found.centres, [(120, 90)], atol=1)
    np.testing.assert_allclose(found.streaks, [(W // 2 + 0.5, TOP + 2.5)], atol=1)


@pytest.mark.parametrize("exposure", [1.0, 1.15])
def test_at_the_table_every_ball_is_found_by_the_cushions_and_pockets(exposure: float) -> None:
    # 4 December 2026: 12 balls, eight of them against a cushion or by a pocket. Before #55 the app found 8
    # to 10 of them, the ones against the cushions as dark slivers.
    empty = cv2.imread(str(FRAMES / "empty-table.png"))
    area = learn(TableLock(ShotSettings()), [empty] * 20)
    assert area is not None
    assert len(find_balls(empty, ShotSettings(), area)) == 0
    frame = cv2.imread(str(FRAMES / "balls-by-the-cushions.png"))
    # At higher exposure the tilted ball by the lower-left pocket fills less of its upright box (#42).
    frame = np.clip(frame * exposure, 0, 255).astype(np.uint8)
    found = find_balls(frame, ShotSettings(), area)
    expected = [(209, 38), (45, 45), (447, 51), (46, 82), (380, 88), (283, 155), (450, 173), (204, 177),
                (47, 192), (449, 231), (118, 239), (49, 242)]  # fmt: skip
    assert len(found) == len(expected)
    for x, y in expected:
        assert min(np.hypot(x - fx, y - fy) for fx, fy in found.centres) <= 2
    white = [
        w for (x, y), w in zip(found.centres, found.whiteness, strict=True) if np.hypot(x - 46, y - 82) <= 2
    ]
    assert white[0] > 0.3  # the white ball against the left cushion (0.0 to 0.1 before)


def test_cue_crossing_the_cushion_does_not_add_a_ball():
    empty = cv2.imread(str(FRAMES / "empty-table.png"))
    area = learn(TableLock(ShotSettings()), [empty] * 20)
    assert area is not None
    frame = cv2.imread(str(FRAMES / "cue-by-the-cushion.png"))
    found = find_balls(frame, ShotSettings(), area)
    assert not found.blurred
    # The cue crosses the left cushion at (42, 80). The nearby yellow ball at (45, 45) is real.
    expected = [
        (45, 45), (380, 88), (417, 101), (439, 106), (283, 127), (283, 155),
        (47, 192), (411, 191), (449, 231), (118, 239), (49, 242),
    ]  # fmt: skip
    assert len(found) == len(expected)
    for x, y in expected:
        assert min(np.hypot(x - fx, y - fy) for fx, fy in found.centres) <= 2


def test_with_the_lamp_off_there_are_no_balls():
    # At the table in the evening the picture is black: all of the table differs from the empty table.
    area = empty_table()
    dark = (table(STILL_BALLS).astype(np.float32) * 0.05).astype(np.uint8)
    assert len(find_balls(dark, ShotSettings(), area)) == 0


def test_calibration_rejects_a_dark_reference_and_recovers_when_the_lamp_comes_on(tmp_path):
    settings = ShotSettings()
    path = tmp_path / "table.json"
    empty = cv2.imread(str(FRAMES / "empty-table.png"))
    dark = (empty * 0.2).astype(np.uint8)
    lock = TableLock(settings, path, CAMERA)
    assert learn(lock, [dark] * 20) is None
    assert not path.exists()

    area = learn(lock, [empty] * 20, start=LEARN_SECONDS)
    assert area is not None
    occupied = cv2.imread(str(FRAMES / "balls-by-the-cushions.png"))
    assert len(find_balls(occupied, settings, area)) == 12

    # A previous version could have saved a dark reference alongside valid geometry.
    assert cv2.imwrite(str(tmp_path / "table-empty.png"), dark)
    assert TableLock(settings, path, CAMERA).area is None


def test_live_calibration_recovers_when_the_table_stays_brighter(tmp_path):
    settings = ShotSettings()
    path = tmp_path / "table.json"
    empty = cv2.imread(str(FRAMES / "empty-table.png"))
    dim = (empty * 0.45).astype(np.uint8)
    assert learn(TableLock(settings, path, CAMERA), [dim] * 20) is not None
    lock = TableLock(settings, path, CAMERA)
    original = lock.area

    assert learn(lock, [empty] * 19, start=LEARN_SECONDS) is original
    assert lock.update(2 * LEARN_SECONDS, dim) is original
    assert learn(lock, [empty] * 19, start=3 * LEARN_SECONDS) is original
    refreshed = lock.update(3 * LEARN_SECONDS + 19 * LEARN_STEP, empty)
    assert refreshed is not original

    occupied = cv2.imread(str(FRAMES / "balls-by-the-cushions.png"))
    reloaded = TableLock(settings, path, CAMERA).area
    assert reloaded is not None
    assert len(find_balls(occupied, settings, reloaded)) == 12


def test_saved_reference_has_a_blurred_ball_removed_from_open_cloth(tmp_path):
    area = empty_table()
    empty = area.empty.copy()
    center = (W // 2, H // 2)
    cv2.circle(empty, center, 15, RED, -1)
    empty = cv2.GaussianBlur(empty, (11, 11), 0)
    path = tmp_path / "table.json"
    assert cv2.imwrite(str(tmp_path / "table-empty.png"), empty)
    path.write_text(json.dumps(area.to_json(CAMERA, "table-empty.png")), encoding="utf-8")
    lock = TableLock.from_file(ShotSettings(), path)
    assert lock.area is not None
    x, y = center
    np.testing.assert_allclose(lock.area.empty[y, x], area.empty[y, x], atol=8)
    np.testing.assert_array_equal(cv2.imread(str(tmp_path / "table-empty.png")), empty)
