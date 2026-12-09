"""The virtual table: what the app sees in one table picture, for the screen to draw.

The screen's *Virtual table* view (key `v`) draws a plain table with the balls the app finds on it, so anyone
can check at a glance that every ball is found and told apart: set the balls up and compare. It uses the shot
detector's own steps and settings (see shots.py): the cloth is the table the detector locked in place
(table_area.py; until it is learnt, the largest patch of cloth colour in this picture), and the balls are the
blobs `find_balls` keeps on it.

Which ball is which comes from the kind of game being played (see game_kinds.py). The camera can't read the
numbers, so each ball is told by its colour and by how much of it is white: almost all of the cue ball, about
half of a striped ball, little of a solid one (only the shine). Each ball found is matched to the nearest
ball of the set, nearest pairs first, each ball of the set at most as often as it is in the set; one too far
from any is left unknown. The balls of the set that nothing was matched to are `missing`: potted, or not
found.

Positions are in pixels of the small picture the detector works on (`picture` gives its size), rounded, so the
answer is small and the screen can scale it to fit. Colours are measured on the full picture.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from itertools import repeat

import cv2
import numpy as np
from ball_colour import CUE_CORE, WHITE_VALUE, white_surface
from frames import Frame
from game_kinds import BallType, GameKind
from shots import Balls, ShotSettings, find_balls, shrink
from table_area import TableArea

OUTLINE_DETAIL = 0.005  # how closely the cloth's outline follows its edge, as a share of its length
BALL_CORE = 0.42  # fraction of a ball's width used as the sampling radius
CUE_CORE_WHITE = 0.65
CUE_MIN_WHITE = 0.45  # require white beyond the centre as well, so a small highlight cannot decide
COLOURED_LEAST = 0.15  # the least share of coloured pixels that gives a ball its colour (else it is white)
# How much of a ball the camera sees white, by pattern.
WHITE_SHARE = {"cue": 0.95, "stripe": 0.5, "solid": 0.05}
COLOUR_SCALE = 50.0  # a colour difference (CIE Lab) this big counts as much as ...
WHITE_SCALE = 0.5  # ... this much difference in the white share
# A ball further than this (in those units) from every ball of the set is not told: a colour difference of
# 40, where the closest two of a set (pool's blue 2 and purple 4) are 24 apart and a pink is 49 from pool's 7.
FARTHEST = 0.8


@dataclass(frozen=True)
class CueIdentity:
    """The index of the tracked cue in this frame, or None when it is unknown or hidden."""

    index: int | None


def hex_colour(bgr: np.ndarray) -> str:
    """A BGR colour as CSS `#rrggbb`."""
    b, g, r = (int(round(c)) for c in bgr)
    return f"#{r:02x}{g:02x}{b:02x}"


def to_lab(bgr: np.ndarray) -> np.ndarray:
    """BGR colours (n, 3) as CIE Lab with L 0-100 and a, b about -128 to 127."""
    lab = cv2.cvtColor(np.asarray(bgr, np.uint8).reshape(-1, 1, 3), cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return lab.astype(np.float32) * np.float32([100 / 255, 1, 1]) - np.float32([0, 128, 128])


def css_to_bgr(colour: str) -> np.ndarray:
    return np.array([int(colour[5:7], 16), int(colour[3:5], 16), int(colour[1:3], 16)], np.uint8)


def measure_ball(frame: Frame, x: float, y: float, radius: float) -> tuple[np.ndarray, float, float]:
    """A ball's colour (BGR), white surface share and evidence for a white cue centre."""
    h, w = frame.shape[:2]
    x0, x1 = max(0, int(x - radius)), min(w, int(x + radius) + 2)
    y0, y1 = max(0, int(y - radius)), min(h, int(y + radius) + 2)
    ys, xs = np.mgrid[y0:y1, x0:x1]
    distance = (xs - x) ** 2 + (ys - y) ** 2
    sample = distance <= radius**2
    pixels = frame[y0:y1, x0:x1][sample]
    return measure_pixels(pixels, distance[sample], radius)


def measure_pixels(
    pixels: np.ndarray, distance_squared: np.ndarray, radius: float
) -> tuple[np.ndarray, float, float]:
    """Measure pigment, white surface share and cue evidence from the selected BGR pixels."""
    if not len(pixels):
        return np.zeros(3), 0.0, 0.0
    white, cue_centre = white_surface(pixels, distance_squared <= (radius * CUE_CORE / BALL_CORE) ** 2)
    share = float(white.mean())
    coloured = pixels[~white]
    has_pigment = len(coloured) >= COLOURED_LEAST * len(pixels)
    if has_pigment and share >= COLOURED_LEAST:
        # A stripe at a rail can include more dark background than band.
        # Keep a bright band when it covers a substantial part of the sample.
        band = coloured[coloured.max(axis=1) >= WHITE_VALUE]
        if len(band) >= COLOURED_LEAST * len(pixels):
            coloured = band
    colour = np.median(coloured if has_pigment else pixels, axis=0)
    if has_pigment and colour.max() >= WHITE_VALUE:
        # Shadows shift bright pigments towards darker neighbours in the palette.
        # Sample the better-lit half after removing white highlights. Dark balls
        # keep their median so reflections do not determine their colour.
        brightness = coloured.sum(axis=1)
        colour = np.median(coloured[brightness >= np.median(brightness)], axis=0)
    return colour, share, cue_centre


def pattern(ball: BallType) -> str:
    return "cue" if ball.cue else "stripe" if ball.stripe else "solid"


def tell_balls(
    colours: np.ndarray,
    whites: np.ndarray,
    kind: GameKind,
    core_whites: np.ndarray | None = None,
    *,
    cue: CueIdentity | None = None,
) -> tuple[list[BallType | None], list[str]]:
    """Which ball of `kind`'s set each ball found is (None when none is near enough), and the names of the
    balls of the set left over, one name per ball (so snooker's reds can be there several times)."""
    types = kind.balls
    if not len(colours):
        return [], [t.name for t in types for _ in range(t.count)]
    found = to_lab(colours)
    expected = to_lab(np.array([css_to_bgr(t.colour) for t in types]))
    colour_gap = np.linalg.norm(found[:, None, :] - expected[None, :, :], axis=2) / COLOUR_SCALE
    white_gap = (
        np.abs(whites[:, None] - np.array([WHITE_SHARE[pattern(t)] for t in types])[None, :]) / WHITE_SCALE
    )
    costs = colour_gap + white_gap
    if core_whites is not None and cue is None:
        # The outer pixels of a cue ball may pick up the colour of the cloth or cushion. A
        # predominantly white centre is independent evidence, while stripes still compete on colour.
        cue_column = np.array([ball.cue for ball in types])
        white_core = (whites >= CUE_MIN_WHITE) & (core_whites >= CUE_CORE_WHITE)
        cue_cost = np.where(white_core, 1 - core_whites, np.inf)
        costs[:, cue_column] = np.minimum(costs[:, cue_column], cue_cost[:, None])
    left = [t.count for t in types]
    told: list[BallType | None] = [None] * len(colours)
    if cue is not None:
        for j, ball in enumerate(types):
            if ball.cue:
                costs[:, j] = np.inf
                if cue.index is not None:
                    told[cue.index] = ball
                    left[j] -= 1
    cue_index = cue.index if cue is not None and cue.index is not None else -1
    # Several warm stripes can be equally close to the same palette colour.
    # Require a meaningful lead before giving a unique stripe to either one.
    for j, ball in enumerate(types):
        if ball.stripe:
            column = costs[:, j].copy()
            if cue_index >= 0:
                column[cue_index] = np.inf
            first, second = np.argsort(column)[:2] if len(column) >= 2 else (-1, -1)
            if (
                first >= 0
                and column[second] <= FARTHEST
                and whites[[first, second]].min() >= CUE_MIN_WHITE
                and column[second] - column[first] < 0.15
            ):
                costs[:, j] = np.inf
    for i, j in zip(*np.unravel_index(np.argsort(costs, axis=None), costs.shape), strict=True):
        if costs[i, j] > FARTHEST:
            break
        if told[i] is None and left[j]:
            told[i] = types[j]
            left[j] -= 1
    return told, [t.name for t, n in zip(types, left, strict=True) for _ in range(n)]


def cloth_layout(small: Frame, table: TableArea) -> dict:
    """The cloth's outline, bounding box and colour in the small picture."""
    outline = cv2.approxPolyDP(table.outline, OUTLINE_DETAIL * cv2.arcLength(table.outline, True), True)
    return {
        "outline": outline.reshape(-1, 2).tolist(),
        "box": list(table.box),
        "colour": hex_colour(np.median(small[table.mask > 0], axis=0)),
    }


def ball_layout(
    frame: Frame,
    balls: Balls,
    small_width: int,
    kind: GameKind | None,
    *,
    measure: Callable[[Frame, float, float, float], tuple[np.ndarray, float, float]] = measure_ball,
    individual_diameters: bool = False,
    cue: CueIdentity | None = None,
) -> tuple[list[dict], list[str]]:
    """Each ball found, with its measured colour and, given a kind of game, which ball it is; and the balls of
    that kind's set not found. Use `individual_diameters` to sample with each detected diameter."""
    scale = frame.shape[1] / small_width  # small picture to full picture
    widths = balls.diameters if individual_diameters else repeat(balls.width, len(balls))
    measured = [
        measure(frame, x * scale, y * scale, BALL_CORE * width * scale)
        for (x, y), width in zip(balls.centres, widths, strict=True)
    ]
    colours = np.array([colour for colour, _, _ in measured]).reshape(-1, 3)
    whites = np.array([white for _, white, _ in measured])
    core_whites = np.array([core for _, _, core in measured])
    if cue is None and kind is not None and balls.whiteness.shape == core_whites.shape:
        # A sampling circle may include the cushion. When the detected blob and
        # the full-resolution centre agree on a single cue, reserve its identity
        # before matching pigment colours. A live track always takes precedence.
        candidates = np.flatnonzero((balls.whiteness >= 0.6) & (core_whites >= 0.5))
        if len(candidates) == 1:
            cue = CueIdentity(int(candidates[0]))
    told, missing = (
        tell_balls(colours, whites, kind, core_whites, cue=cue)
        if kind is not None
        else ([None] * len(balls), [])
    )
    found = []
    for (x, y), colour, white, ball in zip(balls.centres, colours, whites, told, strict=True):
        found.append(
            {
                "x": round(float(x), 1),
                "y": round(float(y), 1),
                "colour": hex_colour(colour),
                "white": round(float(white), 2),
                "ball": None if ball is None else ball.name,
            }
        )
    return found, missing


def kind_layout(kind: GameKind) -> dict:
    """The kind of game and its set of balls, for drawing them."""
    return {
        "name": kind.name,
        "ball_count": kind.ball_count,
        "balls": {
            t.name: {"colour": t.colour, "number": t.number, "stripe": t.stripe, "cue": t.cue}
            for t in kind.balls
        },
    }


def table_layout(
    frame: Frame,
    s: ShotSettings,
    kind: GameKind | None = None,
    table: TableArea | None = None,
    *,
    detections: Balls | None = None,
    cue: CueIdentity | None = None,
) -> dict:
    """The cloth and the balls found in `frame`, as JSON for the screen.

    `picture` is the small picture's [width, height]. `cloth` is None when no cloth was found, else its
    `outline` (points), bounding `box` [x, y, width, height] and `colour`. `balls` has each ball's centre,
    measured colour, white share and which ball of `kind`'s set it is (`ball`, None when not told), and
    `ball_width` is their usual width (0 without balls). With `kind`, `game` is its set of balls and
    `missing` the balls of the set not found. `table` is the table locked in place (`locked` says whether it
    was given and fits this picture); without it, the largest patch of cloth in this picture.
    """
    small = shrink(frame, s.width)
    locked = table is not None and table.fits(small)
    if not locked:
        table = TableArea.of_frame(cv2.cvtColor(small, cv2.COLOR_BGR2HSV), s)
    balls = detections
    if balls is None:
        balls = find_balls(small, s, table) if table is not None else Balls(np.zeros((0, 2)), 0.0)
    found, missing = ball_layout(frame, balls, small.shape[1], kind, cue=cue)
    layout = {
        "picture": [small.shape[1], small.shape[0]],
        "locked": locked,
        "cloth": None if table is None else cloth_layout(small, table),
        "balls": found,
        "ball_width": round(balls.width, 1),
    }
    if kind is not None:
        layout["game"] = kind_layout(kind)
        layout["missing"] = missing
    return layout
