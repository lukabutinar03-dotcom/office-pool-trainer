import cv2
import numpy as np
import pytest
from game_kinds import GAME_KINDS
from layout import BALL_CORE, CueIdentity, ball_layout, css_to_bgr, hex_colour, table_layout, tell_balls
from shots import Balls, ShotSettings, find_balls
from test_shots import BOTTOM, FLOOR, LEFT, RIGHT, STILL_BALLS, TOP, H, W, table
from trails import Trails

SCALE = 3  # the camera's picture is bigger than the small one the balls are found in, as on the table PC
RADIUS = 6.5 * SCALE


def test_sampling_can_use_each_detected_diameter_instead_of_the_median():
    balls = Balls(np.array([[60.0, 60.0], [120.0, 120.0]]), 10.0, diameters=np.array([6.0, 14.0]))
    radii = []

    def measure(_frame, _x, _y, radius):
        radii.append(radius)
        return np.zeros(3), 0.0, 0.0

    frame = np.zeros((H * SCALE, W * SCALE, 3), np.uint8)
    ball_layout(frame, balls, W, None, measure=measure)
    np.testing.assert_allclose(radii, np.array([10, 10]) * BALL_CORE * SCALE)
    radii.clear()
    ball_layout(frame, balls, W, None, measure=measure, individual_diameters=True)
    np.testing.assert_allclose(radii, np.array([6, 14]) * BALL_CORE * SCALE)


def rgb(colour: str) -> tuple[int, int, int]:
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def draw_ball(frame: np.ndarray, x: float, y: float, kind: str, name: str) -> None:
    """A ball of `kind`'s set as the camera sees it from above: solid, or white with a band of colour, with a
    small shine."""
    ball = GAME_KINDS[kind].balls
    t = next(b for b in ball if b.name == name)
    centre = (round(x * SCALE), round(y * SCALE))
    colour = tuple(int(c) for c in css_to_bgr(t.colour))
    if t.stripe:
        cv2.circle(frame, centre, round(RADIUS), (238, 238, 238), -1, cv2.LINE_AA)
        band = np.zeros(frame.shape[:2], np.uint8)
        cv2.circle(band, centre, round(RADIUS), 255, -1)
        band[: centre[1] - round(RADIUS * 0.5)] = 0
        band[centre[1] + round(RADIUS * 0.5) :] = 0
        frame[band > 0] = colour
    else:
        cv2.circle(frame, centre, round(RADIUS), colour, -1, cv2.LINE_AA)
    cv2.circle(frame, (centre[0] - 4, centre[1] - 4), 2, (255, 255, 255), -1)  # the lamp's reflection


def picture(kind: str, balls: list[tuple[float, float, str]]) -> np.ndarray:
    """The table at SCALE times the small picture's size, with `balls` (x, y in the small picture, name)."""
    frame = cv2.resize(table(), (W * SCALE, H * SCALE), interpolation=cv2.INTER_NEAREST)
    for x, y, name in balls:
        draw_ball(frame, x, y, kind, name)
    return frame


def spread(names: list[str]) -> list[tuple[float, float, str]]:
    """`names` laid out on a grid on the cloth, well apart."""
    return [(70 + 55 * (i % 8), 90 + 60 * (i // 8), name) for i, name in enumerate(names)]


@pytest.mark.parametrize("kind", ["8-ball", "9-ball"])
def test_every_pool_ball_is_told_by_its_colour_and_stripe(kind):
    names = [b.name for b in GAME_KINDS[kind].balls]
    layout = table_layout(picture(kind, spread(names)), ShotSettings(), GAME_KINDS[kind])
    assert len(layout["balls"]) == len(names)
    for x, y, name in spread(names):
        (found,) = [b for b in layout["balls"] if abs(b["x"] - x) <= 2 and abs(b["y"] - y) <= 2]
        assert found["ball"] == name
    assert layout["missing"] == []
    assert layout["game"]["name"] == kind and layout["game"]["ball_count"] == len(names)
    assert layout["game"]["balls"]["9"]["stripe"] and not layout["game"]["balls"]["8"]["stripe"]


def test_shaded_yellow_solid_alongside_a_yellow_stripe():
    positions = [(100, 100, "1"), (300, 180, "9")]
    frame = picture("8-ball", positions)
    centre = (100 * SCALE, 100 * SCALE)
    cv2.circle(frame, centre, round(RADIUS), (0, 196, 255), -1)
    # A lighting gradient across the solid shifts its median towards orange.
    ys, xs = np.ogrid[: frame.shape[0], : frame.shape[1]]
    inside = (xs - centre[0]) ** 2 + (ys - centre[1]) ** 2 <= RADIUS**2
    green = np.clip(155 + (xs - centre[0]) * 5, 65, 200)
    frame[:, :, 1][inside] = np.broadcast_to(green, inside.shape)[inside]
    layout = table_layout(frame, ShotSettings(), GAME_KINDS["8-ball"])
    assert [b["ball"] for b in sorted(layout["balls"], key=lambda b: b["x"])] == ["1", "9"]


@pytest.mark.parametrize("with_cue", [True, False])
def test_warm_cue_and_yellow_stripe_with_the_live_tracker(with_cue):
    names = (["cue"] if with_cue else []) + ["9", "1", "11"]
    positions = spread(names)
    frame = picture("8-ball", positions)
    for x, y, name in positions:
        if name in ("cue", "9", "11"):
            cx, cy = x * SCALE, y * SCALE
            ys, xs = np.ogrid[: frame.shape[0], : frame.shape[1]]
            disk = (xs - cx) ** 2 + (ys - cy) ** 2 <= RADIUS**2
            frame[disk] = (95, 220, 228)
            if name == "9":
                frame[disk & (abs(ys - cy) <= RADIUS * 0.45)] = (4, 192, 242)
            if name == "11":
                # A red band off-centre leaves the centre white.
                frame[disk & (xs > cx + RADIUS * 0.15)] = (20, 34, 210)

    kind = GAME_KINDS["8-ball"]
    settings = ShotSettings()
    balls = find_balls(frame, settings)
    direct = table_layout(frame, settings, kind, detections=balls)
    trails = Trails(track_cue=True)
    for i in range(3):
        cue = trails.add(i / 30, balls)
    tracked = table_layout(frame, settings, kind, detections=balls, cue=CueIdentity(cue))
    for layout in (direct, tracked):
        assert [ball["ball"] for ball in sorted(layout["balls"], key=lambda b: b["x"])] == names


def test_a_cue_ball_with_tinted_edges_and_a_real_green_stripe():
    positions = [(150, 120, "cue"), (350, 120, "14")]
    frame = picture("8-ball", positions)
    centre = (150 * SCALE, 120 * SCALE)
    cv2.circle(frame, centre, round(RADIUS), (95, 156, 148), -1)
    cv2.circle(frame, centre, 12, (225, 238, 239), -1)

    layout = table_layout(frame, ShotSettings(), GAME_KINDS["8-ball"])
    cue, stripe = sorted(layout["balls"], key=lambda ball: ball["x"])
    assert 0.45 <= cue["white"] <= 0.65
    assert (cue["ball"], stripe["ball"]) == ("cue", "14")


def test_snooker_reds_and_colours():
    names = ["cue", *["red"] * 6, "yellow", "green", "brown", "blue", "pink", "black"]
    layout = table_layout(picture("snooker", spread(names)), ShotSettings(), GAME_KINDS["snooker"])
    assert sorted(b["ball"] for b in layout["balls"]) == sorted(names)
    assert layout["missing"] == ["red"] * 9  # 15 reds in a set, 6 on the table


def test_balls_not_found_are_missing():
    on_table = ["cue", "1", "9", "5"]
    layout = table_layout(picture("9-ball", spread(on_table)), ShotSettings(), GAME_KINDS["9-ball"])
    assert layout["missing"] == ["2", "3", "4", "6", "7", "8"]


def test_a_ball_of_another_set_is_not_told():
    # A snooker pink on a pool table: no pool ball is pink, so it stays unknown rather than taking a number.
    colours = np.array([css_to_bgr("#f08cb4")])
    told, missing = tell_balls(colours, np.array([0.05]), GAME_KINDS["9-ball"])
    assert told == [None] and len(missing) == 10


def test_without_a_game_the_balls_are_only_found():
    layout = table_layout(table(STILL_BALLS), ShotSettings())
    assert "game" not in layout and "missing" not in layout
    assert [b["ball"] for b in layout["balls"]] == [None] * 3
    found = sorted((b["x"], b["y"], b["colour"]) for b in layout["balls"])
    assert [(round(x), round(y)) for x, y, _ in found] == [(150, 120), (350, 250), (420, 100)]
    red, blue, white = (rgb(c) for _, _, c in found)
    assert red[0] > 180 and red[1] < 100 and red[2] < 100
    assert blue[2] > blue[0]
    assert min(white) > 200
    assert 10 <= layout["ball_width"] <= 14  # drawn 13 px across


def test_the_virtual_table_has_the_cloth_as_found():
    layout = table_layout(table(), ShotSettings())
    assert layout["picture"] == [W, H]
    cloth = layout["cloth"]
    x, y, w, h = cloth["box"]
    assert abs(x - LEFT) <= 10 and abs(y - TOP) <= 10  # the cushions are near enough cloth colour to count
    assert abs(x + w - RIGHT) <= 10 and abs(y + h - BOTTOM) <= 10
    assert (
        4 <= len(cloth["outline"]) <= 20
    )  # the corners and the pockets' notches, not every pixel of the edge
    r, g, b = rgb(cloth["colour"])
    assert b > r  # the office's blue cloth


def test_no_table_in_the_picture():
    layout = table_layout(np.full((H, W, 3), FLOOR, np.uint8), ShotSettings(), GAME_KINDS["8-ball"])
    assert layout["balls"] == [] and layout["ball_width"] == 0
    assert len(layout["missing"]) == 16


def test_hex_colour_is_rgb():
    assert hex_colour(np.array([255, 128, 0])) == "#0080ff"


def test_nearly_identical_stripes_do_not_trade_the_same_number():
    colours = np.array([css_to_bgr("#edbf0a"), css_to_bgr("#eebf0a")])
    for order in (colours, colours[::-1]):
        told, missing = tell_balls(order, np.array([0.51, 0.51]), GAME_KINDS["8-ball"])
        assert "9" in missing
        assert all(ball is None or ball.name != "9" for ball in told)
