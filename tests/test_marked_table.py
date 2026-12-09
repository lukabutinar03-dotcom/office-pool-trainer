import json
from pathlib import Path

import pytest
from compare_detection import learn_full, read_image, score
from shots import ShotSettings, find_balls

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
