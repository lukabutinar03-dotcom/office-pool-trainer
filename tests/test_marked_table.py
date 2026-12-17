import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from compare_detection import learn_full, read_image, score
from shots import ShotSettings, find_balls, packed_rack

FRAMES = Path(__file__).parent / "frames" / "marked-table"
CENTRES = json.loads((FRAMES / "centres.json").read_text())


@pytest.fixture(scope="module")
def calibrated_table():
    empty = [read_image(path) for path in sorted(FRAMES.glob("calibration-*.png"))]
    return learn_full(empty, ShotSettings())


@pytest.mark.parametrize("name", CENTRES)
def test_marked_table_positions(calibrated_table, name):
    balls = find_balls(read_image(FRAMES / name), ShotSettings(), calibrated_table)
    expected = [(x, y, None) for x, y in CENTRES[name]]
    errors = score(expected, balls.centres, [None] * len(balls), radius=3.5)
    assert not errors["missed"] and not errors["phantom"], errors


@pytest.mark.parametrize(
    ("previous_width", "separate_radius"),
    [(0.0, 0), (8.0, 0), (16.0, 0), (0.0, 4), (0.0, 8)],
)
def test_a_tight_rack_from_the_table_camera_is_found(previous_width, separate_radius):
    # These crops show the same patch of cloth with a rack and with the table empty.
    # Reuse the surrounding cloth and rails from the ordinary marked-frame calibration.
    rack = FRAMES.parent / "rack"
    empty = read_image(rack / "empty.png")
    height, width = empty.shape[:2]
    x, y = 337, 100
    region = np.s_[y : y + height, x : x + width]
    references = [read_image(path) for path in sorted(FRAMES.glob("calibration-*.png"))]
    for frame in references:
        frame[region] = empty
    table = learn_full(references, ShotSettings())
    frame = references[0].copy()
    frame[region] = read_image(rack / "ready.png")
    if separate_radius:
        cv2.circle(frame, (200, 145), separate_radius, (255, 255, 255), -1)
    balls = find_balls(frame, ShotSettings(), table, previous_width)

    centres = [
        (354, 137),
        (362, 134),
        (363, 144),
        (371, 129),
        (372, 137),
        (371, 148),
        (379, 122),
        (380, 132),
        (380, 142),
        (379, 152),
        (387, 118),
        (390, 129),
        (390, 139),
        (390, 149),
        (388, 157),
    ]
    if separate_radius:
        centres.append((200, 145))
    expected = [(x, y, None) for x, y in centres]
    errors = score(expected, balls.centres, [None] * len(balls), radius=4)
    assert not errors["missed"] and not errors["phantom"], errors
    pack = packed_rack(balls)
    assert len(pack) >= 8 and (pack[:, 0] > x).all()
