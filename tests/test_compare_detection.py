import argparse

import numpy as np
from compare_detection import (
    curved_calibration,
    geometry,
    local_ball_scale,
    original_colour,
    project_full,
    score,
)
from frames import LENS_CENTRE, LENS_FOCAL
from layout import measure_pixels
from shots import ShotSettings
from table_area import TableArea


def test_local_diameter_scale_accounts_for_both_projection_axes():
    y, x = np.mgrid[:4, :4].astype(np.float32)
    points = np.dstack((2 * x, 8 * y))
    np.testing.assert_allclose(local_ball_scale(points, full_width=400, raw_width=200), 0.5)


def test_mapping_back_to_full_view_agrees_with_the_rotated_opencv_remap():
    size = (960, 540)
    args = argparse.Namespace(
        crop=(230, 145, 520, 370), rotate=90, lens_focal=LENS_FOCAL, lens_centre=LENS_CENTRE, tilt=5
    )
    full = geometry(size, args, ShotSettings(), 1.0)
    h, w = full.camera_pixels.shape[:2]
    ys = np.array([3, h // 2, h - 4, h // 4])
    xs = np.array([w - 4, w // 2, 4, w // 3])
    raw_x, raw_y = full.camera_pixels[ys, xs].T
    view_x, view_y = project_full(size, args, full, raw_x, raw_y)
    np.testing.assert_allclose(view_x, xs, atol=0.1)
    np.testing.assert_allclose(view_y, ys, atol=0.1)

    grid_y, grid_x = np.mgrid[: size[1], : size[0]].astype(np.float32)
    raw = np.random.default_rng(42).integers(0, 256, (size[1], size[0], 3), dtype=np.uint8)
    projected = np.dstack(project_full(size, args, full, grid_x, grid_y))
    px, py = np.moveaxis(projected, -1, 0)
    x, y, radius = float(xs[0]), float(ys[0]), 8.0
    # Match the part of the sampling circle that is inside the presentation.
    distance = (px - x) ** 2 + (py - y) ** 2
    inside = distance <= radius**2
    inside &= (px >= 0) & (py >= 0) & (px <= w - 1) & (py <= h - 1)
    expected = measure_pixels(raw[inside], distance[inside], radius)
    colour, white, core = original_colour(raw, projected, full.camera_pixels, raw, x, y, radius)
    np.testing.assert_array_equal(colour, expected[0])
    assert white == expected[1]
    assert core == expected[2]


def test_positions_are_matched_once_and_unknown_labels_only_count_when_annotated():
    expected = [(0, 0, "cue"), (2, 0, None), (20, 0, "8")]
    points = np.array([[0.5, 0], [-1, 0], [30, 0]])
    result = score(expected, points, [None, None, "8"], radius=2)
    assert result == {
        "missed": [(20, 0, "8")],
        "phantom": [[30, 0]],
        "wrong_labels": [{"expected": (0, 0, "cue"), "found": None}],
        "label_matches": 1,
    }


def test_curved_calibration_preserves_pocket_masks_in_detector_coordinates():
    empty = np.full((60, 100, 3), 140, np.uint8)
    outline = np.array([(10, 10), (90, 10), (90, 50), (10, 50)])
    full = TableArea(outline, (100, 60), [(12, 12, 7)], surface=True, cloth=outline, empty=empty)
    y, x = np.mgrid[:60, :100].astype(np.float32)
    points = np.dstack((99 - x, y))
    variant = argparse.Namespace(transform=lambda frame: frame[:, ::-1])
    curved = curved_calibration([empty], ShotSettings(), full, variant, points)
    for name in ("mask", "search", "centres", "pocket_area", "pocket_margin", "pocket_zone", "from_edge"):
        np.testing.assert_allclose(getattr(curved, name), getattr(full, name)[:, ::-1], atol=1e-5)
