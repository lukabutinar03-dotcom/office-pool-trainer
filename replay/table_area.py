"""Where the table is in the picture: learnt once, then locked in place (#50).

The camera hangs fixed from the lamp and `--crop` cuts its picture, so the table is always in the same place.
Finding it again from the cloth's colour on every frame made it wobble with the lamp, the camera's exposure
and anything blue touching the rail. So it is learnt once: for `LEARN_SECONDS` the cloth's pixels
(`cloth_mask`) are taken every `LEARN_STEP` seconds, a pixel that was cloth in at least half of them is cloth,
and the largest patch of those is the table as the camera sees it. Its edge is ragged where the cloth's colour
is off (the dark line where the cloth meets a cushion, a lamp's reflection), so it is made what a pool table
is: four straight sides, each a line fitted along the patch's edge away from the pockets, meeting at the
corners (`straight_table`).

That patch takes in the cushions where their faces look like cloth. Inside it is the **playing surface**,
inside the cushions' noses (`playing_surface`): on the table's average brightness over the same pictures, each
side is moved in past the last pixels darker than the cloth beside it, the cushion's face in shadow and the
line under its nose. It is a rectangle, as on a real table. The six pockets are found where they really are
(`pockets`): at each corner and halfway along each long side the pocket's hole, near black, is looked for on
the same average picture, and the circle round that place as far as the hole reaches into the surface is cut
out of the table's mask. From then on it does not move, and the virtual table draws it (layout.py).

The balls, though, are not looked for on the playing surface alone (#55). The camera sees each ball from
above, so a ball lying against a cushion shows over the cushion's face, past the cushion's nose and even past
the cloth's edge where that face is in shadow: on the playing surface only its dark inner sliver was left,
which came and went with the light. So the learner also keeps the **empty table's picture**: the median of
the same pictures, pixel by pixel, so someone walking past is not in it. A ball is what differs from it
(shots.py), and that is looked for on the whole table as the camera sees it, cushions' faces included and
`REACH` of its width past them (`TableArea.search`). The cushions, the dark line under their noses, the
pockets and the lamp's light on the cloth are all in the empty table's picture, so they never differ from it.
A ball left lying on the cloth while the table is learnt would be part of that picture, so spots on it that
stand out from the cloth around them are filled in with that cloth (`without_balls`). That can't be done
along the cushions, which stand out themselves: a ball left there is not found until the table is learnt
again, and once it is moved its old spot is found as a ball. So keep the table clear while it is learnt.

It is saved in a file (`table.json` in the `--data` folder, and the empty table's picture next to it,
`table-empty.png`) with the size of the small picture the balls are found on and the camera options that
shape the picture, and used again on the next start, so a restart or a deploy doesn't learn it again. If any
of those change, or the picture is missing, it is learnt again by itself. If the camera itself is moved, or
the light over the table changes for good, delete the file: the app learns the table again when it next
starts (keep the table clear for those 10 seconds).

Until the table is learnt (the first `LEARN_SECONDS` ever, or after a change), the balls are found on the
table as it looks in each frame, as before.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

if TYPE_CHECKING:
    from shots import ShotSettings

log = logging.getLogger("table")

LEARN_SECONDS = 10.0  # seconds of pictures the table is learnt from
LEARN_STEP = 0.5  # seconds between the pictures taken for that
# The share of the picture a table fills: at the table about 0.65. Less than the smallest is no table; more
# than the largest is a picture of one colour all over (a dark or covered camera), where all looks like cloth.
SMALLEST_TABLE = 0.2
LARGEST_TABLE = 0.9
# The stretches of each side, as shares of its length, that its straight line is fitted to: away from the
# pockets in the corners and halfway along.
SIDE_SPANS = ((0.1, 0.4), (0.6, 0.9))
LEAST_FIT = 0.9  # the straight table must cover this share of the patch, and the patch this share of it
NOTCH = 1.5  # pixels: edge points further inside a side's line than this are a notch, not the side
# The pockets: holes darker than this share of the cloth's brightness (at the table the holes are 2 to 20 and
# the cloth about 100, the line under a cushion's nose 50 to 80), looked for within this share of the
# surface's width of each corner and the middle of each long side. The circle cut out reaches this many pixels
# past the hole (its blurred edge), and at least POCKET_LEAST of the width.
POCKET_DARK = 0.4
POCKET_SEARCH = 0.06
POCKET_MARGIN = 2.0
POCKET_LEAST = 0.01
# How far in from a side's outer edge its cushion's nose is looked for, as a share of the table's width (at
# the table the cushions are 2 to 4 % of it), and how much darker than the cloth beside it, as a share of the
# cloth's brightness, the cushion's face and the line under its nose are.
NOSE_BAND = 0.08
NOSE_DARK = 0.85
SMALLEST_SURFACE = (
    0.75  # the playing surface is at least this share of the table, or the noses were not found
)
# How far past the cloth's edge, as a share of the table's width, balls are looked for, and how far past the
# playing surface a ball's centre may be: a ball against a cushion shows over the cushion's face, which is in
# shadow on the long sides at the table and so not cloth, its centre up to 5 pixels past the nose.
REACH = 0.015
# Minimum median lightness on the table (OpenCV's 0–255 Lab L channel) for an empty reference.
MIN_EMPTY_LIGHTNESS = 64
# Above this ratio the reference is too dim for the current lighting.
MAX_LIGHT_RATIO = 2.0


def cloth_mask(hsv: np.ndarray, s: ShotSettings) -> np.ndarray:
    """Pixels that look like the cloth (255): the hue of the middle of the picture, maybe in shadow."""
    h, w = hsv.shape[:2]
    middle = hsv[h // 4 : 3 * h // 4 : 2, w // 4 : 3 * w // 4 : 2].reshape(-1, 3)
    hue, sat, val = np.median(middle, axis=0)
    diff = np.abs(hsv[..., 0].astype(np.int16) - int(hue))
    diff = np.minimum(diff, 180 - diff)  # hue goes round: 179 is next to 0
    cloth = (
        (diff <= s.cloth_hue)
        & (hsv[..., 1] >= sat * s.cloth_saturation)
        & (hsv[..., 2] >= val * s.cloth_shadow)
    )
    return cloth.astype(np.uint8) * 255


def largest_patch(mask: np.ndarray) -> np.ndarray | None:
    """The outline (contour points, shape (n, 1, 2)) of the largest patch of `mask`, or None."""
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    return max(contours, key=cv2.contourArea) if contours else None


class TableArea:
    """The table in the small picture: its outline, filled in as a mask less the `pockets` (centre and
    radius in pixels), how far each pixel of it is from its edge, and its bounding box (x, y, width,
    height). `surface` is True for the playing surface inside the cushions' noses (a learnt table), False for
    the cloth as it looks in one picture, cushions and all.

    A learnt table also has the four corners of the `cloth` as the camera sees it, cushions' faces included,
    and the `empty` table's picture (BGR, the small picture's size). Then `search` is where balls are looked
    for (the cloth and `REACH` past it, so a ball over a cushion's face is seen whole), `centres` where a
    ball's centre may be (the playing surface and `REACH` past it: a ball against a cushion has its centre a
    few pixels either side of the nose), `pocket_area` the calibrated pocket circles, `pocket_margin`
    where the centre margin outside the playing surface overlaps a pocket, `pocket_zone` the pockets
    and their outer jaws, and `empty_lab` the empty table in CIELAB, to compare with."""

    def __init__(
        self,
        outline: np.ndarray,
        size: tuple[int, int],
        pockets: list[tuple[float, float, float]] = (),
        surface: bool = False,
        cloth: np.ndarray | None = None,
        empty: np.ndarray | None = None,
    ):
        self.outline = np.asarray(outline, np.int32).reshape(-1, 1, 2)
        self.size = (int(size[0]), int(size[1]))  # the small picture's width and height
        self.pockets = [(float(x), float(y), float(r)) for x, y, r in pockets]  # centre and radius
        self.surface = surface
        self.cloth = None if cloth is None else np.asarray(cloth, np.float32).reshape(4, 2)
        self.empty = empty
        self.centres: np.ndarray | None = None
        self.search: np.ndarray | None = None
        self.pocket_area: np.ndarray | None = None
        self.pocket_margin: np.ndarray | None = None
        self.pocket_zone: np.ndarray | None = None
        self.hand_search: np.ndarray | None = None
        self.hand_outside: np.ndarray | None = None
        self.empty_lab: np.ndarray | None = None
        self.empty_lightness = 0.0  # the median CIELAB lightness of `empty_lab` on `search`
        w, h = self.size
        self.mask = np.zeros((h, w), np.uint8)
        cv2.drawContours(self.mask, [self.outline], -1, 255, -1)
        self.box = tuple(int(v) for v in cv2.boundingRect(self.outline))
        for x, y, r in self.pockets:
            cv2.circle(self.mask, (round(x), round(y)), round(r), 0, -1)
        self.from_edge = cv2.distanceTransform(self.mask, cv2.DIST_L2, 3)
        if self.cloth is not None and empty is not None and empty.shape[:2] == (h, w):
            grow = 2 * max(1, round(REACH * self.box[2])) + 1
            ellipse = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow, grow))
            cloth_mask = np.zeros((h, w), np.uint8)
            cv2.fillPoly(cloth_mask, [np.round(self.cloth).astype(np.int32)], 255)
            search = cv2.dilate(cloth_mask, ellipse)
            surface = np.zeros((h, w), np.uint8)
            cv2.drawContours(surface, [self.outline], -1, 255, -1)
            centres = cv2.dilate(surface, ellipse)
            pocket_area = np.zeros_like(surface)
            for x, y, r in self.pockets:
                cv2.circle(pocket_area, (round(x), round(y)), round(r), 255, -1)
            pocket_area = pocket_area > 0
            pocket_margin = pocket_area & (surface == 0) & (centres > 0)
            # Glare can extend past a pocket circle along the adjoining cushion. Extend the shot
            # filter by twice the centre margin there, keeping the cloth outside the circle eligible.
            outer_jaws = (cv2.dilate(pocket_area.astype(np.uint8), ellipse, iterations=2) > 0) & (
                surface == 0
            )
            self.set_reference(empty, search, centres, pocket_area, pocket_margin, pocket_area | outer_jaws)

    def set_reference(
        self,
        empty: np.ndarray,
        search: np.ndarray,
        centres: np.ndarray,
        pocket_area: np.ndarray,
        pocket_margin: np.ndarray,
        pocket_zone: np.ndarray,
    ) -> None:
        """Set the empty image and detector masks in this table's picture coordinates."""
        self.empty, self.search, self.centres = empty, search, centres
        self.pocket_area, self.pocket_margin, self.pocket_zone = pocket_area, pocket_margin, pocket_zone
        # A reaching arm continues outside the ball search area. Keep enough of it to identify
        # that crossing, while cutting disconnected foreground well beyond the rails.
        reach = max(1, round(REACH * self.box[2]))
        arm_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (6 * reach + 1, 6 * reach + 1))
        self.hand_search = cv2.dilate(search, arm_kernel)
        self.hand_outside = cv2.dilate(centres, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8)) == 0
        self.empty_lab = cv2.cvtColor(empty, cv2.COLOR_BGR2LAB).astype(np.float32)
        self.empty_lightness = float(np.median(self.empty_lab[::2, ::2, 0][search[::2, ::2] > 0]))

    @classmethod
    def of_frame(cls, hsv: np.ndarray, s: ShotSettings) -> TableArea | None:
        """The table as it looks in one picture: the largest patch of cloth. None when there is no cloth."""
        outline = largest_patch(cloth_mask(hsv, s))
        return None if outline is None else cls(outline, (hsv.shape[1], hsv.shape[0]))

    def fits(self, picture: np.ndarray) -> bool:
        return (picture.shape[1], picture.shape[0]) == self.size

    def to_json(self, camera: str, empty: str | None = None) -> dict:
        """The table as saved in table.json; `empty` names the file the empty table's picture is saved in."""
        data = {
            "camera": camera,
            "size": list(self.size),
            "outline": self.outline.reshape(-1, 2).tolist(),
            "pockets": [[round(v, 1) for v in pocket] for pocket in self.pockets],
            "surface": self.surface,
            "learnt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if self.cloth is not None:
            data["cloth"] = [[round(float(v), 1) for v in corner] for corner in self.cloth]
        if empty is not None:
            data["empty"] = empty
        return data

    @classmethod
    def from_json(cls, data: dict, empty: np.ndarray | None = None) -> TableArea:
        cloth = data.get("cloth")
        return cls(
            np.array(data["outline"], np.int32),
            tuple(data["size"]),
            [tuple(p) for p in data.get("pockets", [])],
            bool(data.get("surface", False)),
            None if cloth is None else np.array(cloth, np.float32),
            empty,
        )


def without_balls(empty: np.ndarray, surface: np.ndarray, s: ShotSettings) -> tuple[np.ndarray, int]:
    """The empty table's picture (BGR) with any ball left lying on the playing surface filled in with the
    cloth around it, and how many pixels were filled. A ball is what stands out by `s.contrast` from the
    median colour of a square wider than two balls; within a ball's width of the `surface`'s edge (its four
    corners) nothing is filled. There the cushions and the pockets' jaws stand out too, and painting out a
    ball over a cushion's face left spots that were found as balls once the table was clear (tried on clips
    from the table)."""
    h, w = empty.shape[:2]
    size = max(3, round(max(s.surround, 2.25 * s.ball_max) * w) // 2 * 2 + 1)  # odd, as medianBlur needs
    around = cv2.medianBlur(empty, size)
    diff = cv2.absdiff(cv2.cvtColor(empty, cv2.COLOR_BGR2LAB), cv2.cvtColor(around, cv2.COLOR_BGR2LAB))
    squared = np.sum(diff.astype(np.float32) ** 2, axis=2)
    inner = np.zeros((h, w), np.uint8)
    cv2.fillPoly(inner, [np.round(surface).astype(np.int32)], 255)
    width = float(np.hypot(*(surface[1] - surface[0])))
    inner = cv2.distanceTransform(inner, cv2.DIST_L2, 3) >= s.ball_max * width
    ball = ((squared >= s.contrast**2) & inner).astype(np.uint8)
    ball = cv2.dilate(ball, np.ones((5, 5), np.uint8)) > 0  # its blurred rim too
    filled = empty.copy()
    filled[ball] = around[ball]
    return filled, int(ball.sum())


def pockets(light: np.ndarray, surface: np.ndarray) -> list[tuple[float, float, float]]:
    """The six pockets where they really are, as centre and radius: for each corner of the playing `surface`
    (four corners in order round it) and the middle of its two long sides, the dark hole near it in the
    table's average brightness `light` that reaches in from the cushions, and the circle round that place
    that takes in as much of the hole as lies on the surface."""
    h, w = light.shape
    inside = np.zeros((h, w), np.uint8)
    cv2.fillPoly(inside, [np.round(surface).astype(np.int32)], 255)
    width = float(np.hypot(*(surface[1] - surface[0])))
    cloth = float(np.median(light[inside > 0]))
    dark = (light < POCKET_DARK * cloth).astype(np.uint8)
    corners = [(float(x), float(y)) for x, y in surface]
    sides = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]
    length = [np.hypot(b[0] - a[0], b[1] - a[1]) for a, b in sides]
    long_sides = (0, 2) if length[0] + length[2] >= length[1] + length[3] else (1, 3)
    middles = [
        ((sides[i][0][0] + sides[i][1][0]) / 2, (sides[i][0][1] + sides[i][1][1]) / 2) for i in long_sides
    ]
    ys, xs = np.mgrid[0:h, 0:w]
    found = []
    for x, y in corners + middles:
        distance = np.hypot(xs - x, ys - y)
        near = dark & (distance <= POCKET_SEARCH * width)
        count, labels = cv2.connectedComponents(near)
        # The hole is what comes in from the cushions: a dark patch with a part off the surface.
        holes = [i for i in range(1, count) if ((labels == i) & (inside == 0)).any()]
        on_surface = np.isin(labels, holes) & (inside > 0)
        reach = float(distance[on_surface].max()) + POCKET_MARGIN if on_surface.any() else 0.0
        found.append((x, y, max(reach, POCKET_LEAST * width)))
    return found


def nose_depth(profile: np.ndarray) -> int:
    """How far in from a side's outer edge the playing cloth starts, given the cloth's brightness at each
    depth (pixels in): just past the last depth darker than `NOSE_DARK` of the cloth further in (its median
    over the inner 40 % of the band)."""
    cloth = float(np.median(profile[round(0.6 * len(profile)) :]))
    dark = np.flatnonzero(profile < NOSE_DARK * cloth)
    return int(dark.max()) + 1 if len(dark) else 0


def playing_surface(light: np.ndarray, table: np.ndarray) -> np.ndarray:
    """The four corners of the playing surface inside the cushions' noses, from the `table`'s corners and its
    average brightness `light`. The table is straightened into a rectangle; for each side the brightness at
    each depth in from its edge is the median along the side away from the pockets (a ball or two lying there
    do not count); the side moves in by `nose_depth`; and the corners are mapped back."""
    w = max(2, round(float(np.hypot(*(table[1] - table[0])))))
    h = max(2, round(float(np.hypot(*(table[3] - table[0])))))
    flat_corners = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    to_flat = cv2.getPerspectiveTransform(table.astype(np.float32), flat_corners)
    flat = cv2.warpPerspective(light, to_flat, (w, h), flags=cv2.INTER_LINEAR)
    band = max(5, round(NOSE_BAND * w))
    cols = np.concatenate([np.arange(round(a * w), round(b * w)) for a, b in SIDE_SPANS])
    rows = np.concatenate([np.arange(round(a * h), round(b * h)) for a, b in SIDE_SPANS])
    depths = np.arange(band)
    top = nose_depth(np.median(flat[depths][:, cols], axis=1))
    bottom = nose_depth(np.median(flat[h - 1 - depths][:, cols], axis=1))
    left = nose_depth(np.median(flat[rows][:, depths], axis=0))
    right = nose_depth(np.median(flat[rows][:, w - 1 - depths], axis=0))
    x0, y0, x1, y1 = left, top, w - 1 - right, h - 1 - bottom
    inner = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
    back = cv2.perspectiveTransform(inner.reshape(-1, 1, 2), np.linalg.inv(to_flat))
    return back.reshape(4, 2)


def side_points(patch: np.ndarray) -> list[np.ndarray]:
    """Points along the edge of `patch` (a filled mask) on each side, top, right, bottom and left, taken only
    along the stretches `SIDE_SPANS`, away from the pockets."""
    x, y, w, h = cv2.boundingRect(patch)
    top, right, bottom, left = [], [], [], []
    for a, b in SIDE_SPANS:
        for c in range(x + round(a * w), x + round(b * w)):
            rows = np.flatnonzero(patch[y : y + h, c])
            if len(rows):
                top.append((c, y + rows[0]))
                bottom.append((c, y + rows[-1]))
        for r in range(y + round(a * h), y + round(b * h)):
            cols = np.flatnonzero(patch[r, x : x + w])
            if len(cols):
                left.append((x + cols[0], r))
                right.append((x + cols[-1], r))
    return [np.array(p, np.float32).reshape(-1, 2) for p in (top, right, bottom, left)]


def crossing(p: np.ndarray, q: np.ndarray) -> tuple[float, float] | None:
    """Where two lines (vx, vy, x0, y0, as cv2.fitLine gives them) cross; None when they are parallel."""
    vx1, vy1, x1, y1 = (float(v) for v in p)
    vx2, vy2, x2, y2 = (float(v) for v in q)
    det = vx1 * vy2 - vy1 * vx2
    if abs(det) < 1e-6:
        return None
    t = ((x2 - x1) * vy2 - (y2 - y1) * vx2) / det
    return x1 + t * vx1, y1 + t * vy1


def fit_line(points: np.ndarray) -> np.ndarray | None:
    return cv2.fitLine(points, cv2.DIST_HUBER, 0, 0.01, 0.01).ravel() if len(points) >= 10 else None


def outward_of(line: np.ndarray, points: np.ndarray, axis: int, outward: int) -> np.ndarray:
    """How far each point lies outside `line`, in pixels across the side (negative: inside)."""
    along = 1 - axis
    v, p0 = line[:2], line[2:]
    on_line = p0[axis] + (points[:, along] - p0[along]) * v[axis] / v[along]
    return (points[:, axis] - on_line) * outward


def outer_line(points: np.ndarray, axis: int, outward: int) -> np.ndarray | None:
    """A straight line along the outer edge of one side's `points`, taken along its two stretches
    (`SIDE_SPANS`). A notch or a dark line only ever cuts into the cloth, never out of it, and can cut along a
    whole stretch (the line where the cloth meets the cushion, between two pockets). So lines are fitted to
    each stretch and to both, the one with the fewest points more than `NOTCH` pixels outside it is the edge,
    and it is fitted again to the points on it. `axis` is the coordinate across the side (1 for top and
    bottom, 0 for left and right) and `outward` +1 or -1, the way out of the table along it."""
    along = 1 - axis
    if len(points) < 10 or np.ptp(points[:, along]) < 1:
        return None
    split = points[:, along] < np.median(points[:, along])
    candidates = [line for line in map(fit_line, (points, points[split], points[~split])) if line is not None]
    candidates = [line for line in candidates if abs(line[along]) > 0.5]  # along the side, not across it
    if not candidates:
        return None
    best = min(candidates, key=lambda line: int((outward_of(line, points, axis, outward) > NOTCH).sum()))
    on_it = points[np.abs(outward_of(best, points, axis, outward)) <= NOTCH]
    return fit_line(on_it) if len(on_it) >= 10 else best


def straight_table(patch: np.ndarray) -> np.ndarray | None:
    """The four corners (top left, top right, bottom right, bottom left) of the table in `patch`, a filled
    mask of the cloth as the camera sees it: a straight line fitted along the outer edge of each side, where
    they cross. None if a side can't be fitted."""
    top, right, bottom, left = side_points(patch)
    lines = [
        outer_line(top, 1, -1),
        outer_line(right, 0, 1),
        outer_line(bottom, 1, 1),
        outer_line(left, 0, -1),
    ]
    if any(line is None for line in lines):
        return None
    top, right, bottom, left = lines
    corners = [crossing(top, left), crossing(top, right), crossing(bottom, right), crossing(bottom, left)]
    if any(c is None for c in corners):
        return None
    return np.array(corners, np.float32)


class TableLearner:
    """Learns the table from pictures taken every `step` seconds over `seconds`: the pixels that were cloth in
    at least half of them, the largest patch, made straight (`straight_table`); then the playing surface
    inside the cushions (`playing_surface`), with its pockets cut out. Someone leaning over the table for a
    moment, or blue jeans against the rail, are in too few of them to count."""

    def __init__(self, settings: ShotSettings, seconds: float = LEARN_SECONDS, step: float = LEARN_STEP):
        self.settings = settings
        self._needed = max(1, round(seconds / step))
        self._step = step
        self._votes: np.ndarray | None = None
        self._light: np.ndarray | None = None  # the pictures' brightness (HSV value), added up
        self._pictures: list[np.ndarray] = []  # for the empty table's picture
        self._count = 0
        self._last: float | None = None

    def reset(self) -> None:
        self._votes = None
        self._light = None
        self._pictures = []
        self._count = 0
        self._last = None

    def add(self, t: float, small: np.ndarray) -> TableArea | None:
        """Take `small` (the small picture, BGR) if it is time for the next one; the table once learnt."""
        if self._last is not None and t - self._last < self._step:
            return None
        if self._votes is not None and self._votes.shape != small.shape[:2]:
            self.reset()  # the picture changed size: start again
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        cloth = cloth_mask(hsv, self.settings) > 0
        if self._votes is None:
            self._votes = np.zeros(cloth.shape, np.uint16)
            self._light = np.zeros(cloth.shape, np.float32)
        self._votes += cloth
        self._light += hsv[..., 2]
        self._pictures.append(small.copy())
        self._count += 1
        self._last = t
        if self._count < self._needed:
            return None
        mostly = (self._votes * 2 >= self._count).astype(np.uint8) * 255
        light = self._light / self._count
        empty = np.median(np.stack(self._pictures), axis=0).astype(np.uint8)
        self.reset()
        outline = largest_patch(mostly)
        if outline is None or not SMALLEST_TABLE <= cv2.contourArea(outline) / mostly.size <= LARGEST_TABLE:
            log.info("table: not found yet, looking again")
            return None
        patch = np.zeros_like(mostly)
        cv2.drawContours(patch, [outline], -1, 255, -1)
        corners = straight_table(patch)
        fit = 0.0 if corners is None else cv2.contourArea(corners) / cv2.contourArea(outline)
        if not LEAST_FIT <= fit <= 1 / LEAST_FIT:
            log.info("table: its sides are not straight, looking again")
            return None
        surface = playing_surface(light, corners)
        if cv2.contourArea(surface) < SMALLEST_SURFACE * cv2.contourArea(corners):
            log.info("table: the cushions' noses were not found, looking again")
            return None
        size = (mostly.shape[1], mostly.shape[0])
        empty, filled = without_balls(empty, surface, self.settings)
        if filled:
            log.info("table: %d pixels of balls left on the cloth were filled in on the empty table", filled)
        area = TableArea(np.round(surface), size, pockets(light, surface), True, corners, empty)
        if area.empty_lightness < MIN_EMPTY_LIGHTNESS:
            log.info("table: too dark to learn the empty table, looking again")
            return None
        return area


class TableLock:
    """The table, locked in place: loaded from `path` if it was learnt with the same `camera` options, else
    learnt from the first pictures and saved there. Without `path` (a clip, a test) it is only learnt."""

    def __init__(self, settings: ShotSettings, path: Path | None = None, camera: str = ""):
        self.path = path
        self.camera = camera
        self._settings = settings
        self._learner = TableLearner(settings)
        self._learning_brighter = False
        self.area: TableArea | None = self._load()

    @classmethod
    def from_file(cls, settings: ShotSettings, path: Path) -> TableLock:
        """The table as the app saved it in `path` (its table.json), whatever camera options it was learnt
        with, and never saved again: for find_shots.py on clips recorded from the app's own stream."""
        lock = cls(settings)
        lock.path = path
        lock.area = lock._load(check_camera=False)
        lock.path = None
        return lock

    def _load(self, check_camera: bool = True) -> TableArea | None:
        if self.path is None or not self.path.exists():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if check_camera and data.get("camera") != self.camera:
                log.info(
                    "table: the camera options changed since %s was saved; learning the table again",
                    self.path,
                )
                return None
            empty = None
            if "empty" in data and "cloth" in data:
                empty = cv2.imread(str(self.path.with_name(data["empty"])), cv2.IMREAD_COLOR)
            if empty is None:
                log.info(
                    "table: %s has no picture of the empty table; learning the table again (keep it clear)",
                    self.path,
                )
                return None
            empty, _ = without_balls(empty, np.asarray(data["outline"], dtype=np.float32), self._settings)
            area = TableArea.from_json(data, empty)
            if area.search is None:
                raise ValueError("the empty table's picture is not the table's size")
            if area.empty_lightness < MIN_EMPTY_LIGHTNESS:
                raise ValueError("the empty table's picture is too dark")
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("table: cannot read %s (%s); learning the table again", self.path, e)
            return None
        log.info("table: locked in place as saved in %s, box %s", self.path, area.box)
        return area

    def _save(self, area: TableArea) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            empty = self.empty_path()
            if area.empty is not None:
                part = empty.with_name(f"{empty.stem}.part{empty.suffix}")  # cv2 picks the format by it
                if not cv2.imwrite(str(part), area.empty):
                    raise OSError(f"cannot write {part}")
                os.replace(part, empty)
            part = self.path.with_suffix(".part")
            part.write_text(json.dumps(area.to_json(self.camera, empty.name)), encoding="utf-8")
            os.replace(part, self.path)
        except OSError as e:
            log.warning("table: cannot save %s (%s); it will be learnt again on the next start", self.path, e)

    def empty_path(self) -> Path:
        """Where the empty table's picture is saved: next to the table's file (table-empty.png)."""
        assert self.path is not None
        return self.path.with_name(f"{self.path.stem}-empty.png")

    def update(self, t: float, small: np.ndarray) -> TableArea | None:
        """The locked table for the small picture `small`, or None while it is being learnt."""
        area = self.area
        if area is not None:
            if area.fits(small):
                if self.path is None or not self._too_bright(small, area):
                    if self._learning_brighter:
                        self._learner.reset()
                        self._learning_brighter = False
                    return area
                if not self._learning_brighter:
                    log.info("table: the reference is too dim; learning again if the brighter light stays")
                    self._learning_brighter = True
            else:
                log.info("table: the picture is now %dx%d, not %dx%d; learning the table again",
                         small.shape[1], small.shape[0], *area.size)  # fmt: skip
                self._learner.reset()
                self._learning_brighter = False
                self.area = None
        area = self._learner.add(t, small)
        if area is not None:
            self.area = area
            self._learning_brighter = False
            self._save(area)
            where = f", saved in {self.path} (delete it if the camera is moved)" if self.path else ""
            log.info("table: learnt and locked in place, box %s%s", area.box, where)
        return self.area

    @staticmethod
    def _too_bright(small: np.ndarray, area: TableArea) -> bool:
        sampled = cv2.cvtColor(small[::2, ::2], cv2.COLOR_BGR2LAB)
        lightness = np.median(sampled[..., 0][area.search[::2, ::2] > 0])
        return lightness > MAX_LIGHT_RATIO * area.empty_lightness
