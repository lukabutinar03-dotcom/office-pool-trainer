"""Shot detection on the table camera: a ball starts moving, then every ball is still again.

Only the balls count. People walking round the table, a cue being lined up, an arm over the cloth or its
shadow are not balls, so they never start or extend a shot. On every frame:

1. The table: learnt once from the cloth's colour and then locked in place, since the camera doesn't move
   (table_area.py). Until it is learnt, the table as it looks in each frame.
2. Find the balls: on the locked table, blobs whose colour differs from the empty table's picture at the
   same spot (#55). The cushions, the dark line under their noses, the pockets and the lamp's light on the
   cloth are in that picture too, so only what lies on the table differs, and a ball against a cushion is
   found whole, over the cushion's face where the camera sees it. The empty table's lightness is first
   scaled to the picture's, for the camera's exposure. Until the table is learnt: blobs whose colour stands
   out from the cloth around them (not from one cloth colour for the whole table: the lamp lights the cloth
   unevenly), away from the cloth's edge. Either way a blob must be ball-sized for this table and round or
   oval; two or more balls touching make one blob, which is cut into its balls (`touching_balls`). On a
   calibrated table, a long, narrow strip of foreground can reveal a cue across the rail. A fast ball
   blurs into a streak too long or thin for a ball. Streaks are used for trails (see trails.py).
3. Match every ball with the nearest ball a frame ago and `gap` seconds ago (only when each is the other's
   nearest, so a ball that reappears from under a hand is not taken for a moving one). A ball has moved if
   it is `move` ball widths or more from its match, and from every spot a ball was found on in the `jitter`
   seconds before that: a still ball found a few pixels off, back and forth, keeps coming back to them.
   Comparing with a moment ago as well as the last frame also sees a ball that is only creeping. A ball
   beside a large foreground patch reaching in over a cushion is visible but is not evidence of a shot.

A shot starts with the first frame in which a ball moved and ends once no ball has moved for `still`
seconds. Ball movement that is too short (a nudge) or too long (racking) is not a shot. All thresholds are
settings, tuned on clips filmed at the table with `find_shots.py`. This runs on a small copy of the picture
and costs a few milliseconds per frame.
"""

from __future__ import annotations

import collections
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

import cv2
import numpy as np
from ball_colour import CUE_CORE, white_surface
from frames import Frame
from table_area import MAX_LIGHT_RATIO, TableArea, TableLock

MAX_FRAME_GAP = 1.0  # seconds without frames (a camera reconnecting) that start detection afresh
MAX_JUMP = (
    2.0  # ball widths: a ball further than this from where it was is not the same ball (3 m/s at 30 fps)
)
RESTING_BALL_RADIUS = 0.45  # part of a diameter: the centre of a stationary, partly detected ball can shift
HAND_NEAR = 1.5  # ball widths between a reaching arm and a ball it could be handling
HAND_EXISTING_BALL = 1.25  # a ball already visible here can be waiting to be struck
HAND_CONTACT = 1.8  # match a handled ball after a gap or carry handling through a collision
HAND_MEMORY = 0.35  # seconds to retain the last movement of a handled ball
# On the table learnt, a picture this much darker or lighter than the empty table (its median lightness) is
# not the table as it is played on (the lamp off at night, the camera covered), and has no balls.
LIGHT_RANGE = (0.5, MAX_LIGHT_RATIO)
# Two or more balls touching are one blob. A blob with enough area for two balls is checked for multiple
# cores, even if its outline also fits the size and shape of a single ball. Each ball's
# core is where the blob is at least CORE of its widest from its edge (the middle of a ball; where two touch
# it is narrower), and each of its pixels goes to the nearest core. Only a blob of at most SPLIT_MOST balls is
# cut (a cue, an arm and their shadow are much bigger: cut up, some pieces looked like balls), and every piece
# must be a ball as wide as the others, give or take SPLIT_PIECE of it.
CORE = 0.8
SPLIT_MOST = 4
SPLIT_PIECE = 0.3
MAX_CLUSTER_BALLS = 22  # a full snooker set
MIN_CLUSTER_COVERAGE = 0.7  # only keep a partial split if most of the patch can be explained by balls
RACK_ROWS = 5
RACK_BALLS = RACK_ROWS * (RACK_ROWS + 1) // 2
# A 9-ball rack with one missed detection can still show a dense, near-touching pack.
BREAK_MIN_PACK = 8
BREAK_PACK_RADIUS = 2.6  # ball widths from a ball near the middle of the rack
BREAK_NEIGHBOUR = 1.4  # ball widths between neighbouring centres
BREAK_PACK_SHARE = 0.8  # most visible balls belong to the rack before a break
DIFF_SURROUND_SCALE = 8 / 3  # keep a rack from dominating the estimate of the lighting change
# The cue is several ball widths long, even when only a ball-sized patch lies inside the search area.
CUE_LINE_LENGTH = 5.0  # multiples of the smallest ball diameter
CUE_LINE_GAP = 1.0  # multiples of the smallest ball diameter, to bridge changes in background contrast
CUE_LINE_DISTANCE = 0.35  # candidate diameters from the centre to a shaft edge
CUE_SHAFT_FILL = 0.55  # how much of the shaft edge should have foreground consistently on one side
# A ball rolling fast, blurred along its way (#40). The faster it rolls the longer and thinner its streak:
# what stands out of it gets thinner as each spot sees the ball for less of the camera's exposure.
STREAK_ACROSS = (0.5, 1.15)  # how wide a streak is across, in ball widths: not a cue, not an arm
STREAK_LONGEST = 6.0  # ball widths: the longest streak (a ball rolls about this far in 1/30 s of a break)
STREAK_FILL = 0.75  # the least share of its box, turned along it, that a streak fills


@dataclass(frozen=True)
class ShotSettings:
    """When balls count as moving, and when that makes a shot. Command-line options in `options.py`."""

    still: float = 1.5  # seconds without a ball moving that end a shot
    shortest: float = 0.5  # seconds (with `gap` included): shorter ball movement is not a shot (a nudge)
    longest: float = 20.0  # seconds: longer ball movement is not a shot (racking)
    width: int = 520  # width of the small picture the balls are found on, in pixels
    gap: float = 0.3  # seconds back to the second picture a ball is compared with
    move: float = 0.15  # how far a ball must move to count, in ball widths
    jitter: float = 1.0  # seconds before `gap` of spots a ball must have left to count as moving
    cloth_hue: int = 12  # how far a colour's hue (0-179) may be from the cloth's to count as cloth
    cloth_shadow: float = 0.35  # how dark the cloth may get in a shadow, as a share of its brightness
    cloth_saturation: float = 0.4  # how grey the cloth may get, as a share of its colour strength
    ball_min: float = 0.015  # the smallest ball, as a share of the cloth's width
    ball_max: float = 0.045  # the largest ball, as a share of the cloth's width
    roundness: float = 0.6  # the least share of its bounding box a ball fills (a circle fills 0.79)
    # How many times wider than tall (or taller than wide) a ball may look. --straighten stretches the picture
    # towards its edges, so balls near the cushions look like ovals up to about 1.8 times as wide as tall.
    aspect: float = 2.2
    # Until the table is learnt: how far a ball's centre must be from the cloth's edge (a share of its width)
    edge: float = 0.02
    # On the table learnt (table_area.py): how far a ball's colour is from the empty table's at the same spot
    # (CIELAB distance, 0-255). At the table the balls are 40 or more from it, the cloth a few.
    differ: float = 30.0
    contrast: float = 35.0  # how far a ball's colour is from the cloth around it (CIELAB distance, 0-255)
    surround: float = 0.06  # how far around a spot the cloth's colour is taken from, as a share of the width
    # Inside a pocket, small reflections can resemble balls. Require this equivalent diameter
    # as a share of the playing width for blobs fully contained in a pocket circle.
    pocket_ball_min: float = 0.024


@dataclass(frozen=True)
class Shot:
    """One shot: when the first ball started moving and when the last one stopped (feed clock seconds)."""

    start: float
    end: float
    replay_key: str | None = field(default=None, compare=False)
    is_break: bool = field(default=False, compare=False)
    starting_balls: int | None = field(default=None, compare=False)

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Balls:
    """The balls found in one picture: their centres (pixels in the small picture), their usual width, how
    white each one is (for the cue ball's trail, see trails.py) and the small picture's width. Also the
    streaks of balls rolling too fast to look round, for the trails: their middles and which way each runs
    (a unit vector, either way along it). They are not in `centres` or `len`, so they never make a shot."""

    centres: np.ndarray  # shape (n, 2)
    width: float  # median ball width in pixels, 0 when no ball was found
    whiteness: np.ndarray = field(default_factory=lambda: np.zeros(0))  # shape (n,), 0 to 1
    picture_width: int = 0
    streaks: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # shape (m, 2)
    directions: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))  # shape (m, 2)
    near_occlusion: frozenset[int] = frozenset()  # ball indices near a large obstruction from a cushion
    in_pocket_zone: frozenset[int] = frozenset()  # indices near a pocket, for shot motion
    diameters: np.ndarray = field(default_factory=lambda: np.zeros(0))  # equal-area widths in the small image
    pigments: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))  # BGR hue, NaN if unreliable
    blurred: frozenset[int] = frozenset()  # round hits superseded by a streak for trail tracking only
    blocked_pockets: frozenset[int] | None = None  # None when the calibrated view is unavailable

    def __len__(self) -> int:
        return len(self.centres)


NO_BALLS = Balls(np.zeros((0, 2)), 0.0)


def packed_rack(balls: Balls) -> np.ndarray:
    """Find a compact group of near-touching balls before the shot."""
    excluded = balls.near_occlusion | balls.in_pocket_zone
    centres = np.delete(balls.centres, sorted(excluded), axis=0)
    if len(centres) < BREAK_MIN_PACK or not balls.width:
        return NO_BALLS.centres
    distances = np.linalg.norm(centres[:, None] - centres, axis=-1) / balls.width
    packed = (distances <= BREAK_NEIGHBOUR).sum(axis=1) >= 3  # itself and two neighbours
    groups = (distances <= BREAK_PACK_RADIUS) & packed
    largest = groups[groups.sum(axis=1).argmax()]
    needed = max(BREAK_MIN_PACK, BREAK_PACK_SHARE * len(centres))
    if largest.sum() < needed:
        return NO_BALLS.centres
    # Include the corners of a full triangle once the dense core qualifies as a rack.
    return centres[(distances[largest] <= BREAK_NEIGHBOUR).any(axis=0)]


def shrink(frame: Frame, width: int) -> Frame:
    h, w = frame.shape[:2]
    if w <= width:
        return frame
    return cv2.resize(frame, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)


def stands_out(small: Frame, inside: np.ndarray, s: ShotSettings) -> np.ndarray:
    """Pixels whose colour is at least `contrast` from the typical colour around them (the median of a square
    `surround` wide, much bigger than a ball, so it is the cloth's colour there). 255 where it stands out.

    Outside the table (`inside` is 0) counts as the cloth's average colour: near a cushion or a pocket the
    square is half rail or more, and its median would make the cloth along the edge stand out, joined to any
    ball lying against the cushion."""
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)
    filled = lab.copy()
    filled[inside == 0] = cv2.mean(lab, mask=inside)[:3]
    # The cloth changes colour only slowly across the table, so it is taken on a picture a quarter the size
    # (a median over a big square costs a lot more than the rest of finding the balls) and scaled back up.
    h, w = lab.shape[:2]
    tiny = cv2.resize(filled, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    size = max(3, round(s.surround * tiny.shape[1]) // 2 * 2 + 1)  # odd, as medianBlur needs
    around = cv2.resize(cv2.medianBlur(tiny, size), (w, h), interpolation=cv2.INTER_LINEAR)
    diff = cv2.absdiff(lab, around).astype(np.float32)
    squared = cv2.transform(cv2.multiply(diff, diff), np.ones((1, 3), np.float32))  # summed over L, a and b
    return (squared >= s.contrast**2).astype(np.uint8) * 255


def differs(
    small: Frame, table: TableArea, s: ShotSettings, *, across_rails: bool = False
) -> np.ndarray | None:
    """Pixels where `small` differs from the empty table's picture by at least `differ`, on the part of the
    `table` balls are looked for (255 there), once the empty table is lit as this picture is. Use
    `across_rails` to keep foreground outside the search area when looking for the rest of a cue shaft.

    The light on the table changes with daylight and the camera's exposure. These changes are usually
    smooth across the table, while a ball is small and sharp. Subtract the median difference in each
    neighbourhood to keep balls and preserve the sharp edges of the cushions and pockets.
    None when this picture is not half to twice as light as the empty table (`LIGHT_RANGE`): the lamp over
    the table is off or the camera covered."""
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).astype(np.float32)
    lightness = float(np.median(lab[::2, ::2, 0][table.search[::2, ::2] > 0]))
    if not LIGHT_RANGE[0] <= lightness / max(1.0, table.empty_lightness) <= LIGHT_RANGE[1]:
        return None
    diff = lab - table.empty_lab
    h, w = diff.shape[:2]
    tiny = cv2.resize(diff, (max(1, w // 8), max(1, h // 8)), interpolation=cv2.INTER_AREA)
    size = max(3, round(DIFF_SURROUND_SCALE * s.surround * tiny.shape[1]) // 2 * 2 + 1)
    # OpenCV needs unsigned 8-bit pixels for large medians. Encode signed offsets about 128.
    encoded = np.clip(np.rint(tiny) + 128, 0, 255).astype(np.uint8)
    median = cv2.medianBlur(encoded, size).astype(np.float32) - 128
    diff -= cv2.resize(median, (w, h), interpolation=cv2.INTER_LINEAR)
    squared = cv2.transform(diff * diff, np.ones((1, 3), np.float32))  # summed over L, a and b
    foreground = (squared >= s.differ**2).astype(np.uint8) * 255
    return foreground if across_rails else cv2.bitwise_and(foreground, table.search)


def has_local_contrast(
    small: Frame,
    empty_lab: np.ndarray,
    labels: np.ndarray,
    blob: int,
    box: tuple[int, int, int, int],
    threshold: float,
) -> bool:
    """Check that the foreground changes more than the lighting immediately around the blob."""
    x, y, w, h = box
    height, width = labels.shape
    region = np.s_[max(0, y - 2) : min(height, y + h + 2), max(0, x - 2) : min(width, x + w + 2)]
    nearby = labels[region]
    inside = nearby == blob
    ring = (cv2.dilate(inside.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & (nearby == 0)
    if not ring.any():
        return True
    change = cv2.cvtColor(small[region], cv2.COLOR_BGR2LAB) - empty_lab[region]
    residual = change[inside] - np.median(change[ring], axis=0)
    return np.median(np.sum(residual * residual, axis=1)) >= threshold**2


def touching_balls(blob: np.ndarray) -> list[np.ndarray]:
    """The balls in a `blob` (a mask, 1 on it, with an empty pixel all round) of balls touching each other:
    a mask for each, cut at its `CORE`. An empty list if it has only one core."""
    from_edge = cv2.distanceTransform(blob, cv2.DIST_L2, 3)
    cores = (from_edge >= CORE * from_edge.max()).astype(np.uint8)
    if cv2.connectedComponents(cores)[0] < 3:  # the background and one core
        return []
    return split_at_cores(blob, cores)


def split_at_cores(blob: np.ndarray, cores: np.ndarray) -> list[np.ndarray]:
    """Assign each foreground pixel to its nearest core."""
    _, nearest = cv2.distanceTransformWithLabels(1 - cores, cv2.DIST_L2, 3, labelType=cv2.DIST_LABEL_CCOMP)
    return [((nearest == k) & (blob > 0)).astype(np.uint8) for k in np.unique(nearest[cores > 0])]


def crowded_balls(
    blob: np.ndarray, raw: np.ndarray, picture: Frame, smallest: float, diameter: float
) -> list[np.ndarray]:
    """Find separate ball centres in a dense cluster. Use the original gaps and colour edges as
    boundaries for the centre search, then use the cleaned foreground to measure the pieces."""
    lab = cv2.cvtColor(picture, cv2.COLOR_BGR2LAB)
    edges = cv2.Canny(lab, 70, 130)
    foreground = np.pad((raw > 0) & (blob > 0), 1).astype(np.uint8)
    if not foreground.any():
        return []
    interiors = foreground & np.pad(edges == 0, 1)
    distances = cv2.distanceTransform(foreground, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    from_edge = cv2.distanceTransform(interiors, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    # Colour edges can also be markings on a ball. Give them less weight than gaps in the foreground.
    distances = np.minimum(distances, from_edge + 2.0)
    if not diameter:
        # With no isolated ball to measure, estimate the scale from the larger interiors.
        diameter = max(smallest, 2 * float(np.percentile(distances[distances > 0], 99)))
    # A centre is the deepest point within about one ball radius. Nearby stripe edges and narrow
    # gaps should not become their own centres. A wide flat ridge has no distinct centre.
    radius = max(1, round(0.45 * diameter))
    nearby = np.ones((2 * radius + 1, 2 * radius + 1), np.uint8)
    peaks = ((distances == cv2.dilate(distances, nearby)) & (distances >= 0.26 * diameter)).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(peaks)
    if not 2 <= count - 1 <= MAX_CLUSTER_BALLS:
        return []
    if np.any(stats[1:, 2:4] > radius):
        return []
    return split_at_cores(np.pad(blob, 1), peaks)


def round_cluster_parts(blob: np.ndarray, picture: Frame, diameter: float) -> list[np.ndarray]:
    """Propose cuts from short round edges when the interiors of adjacent balls run together."""
    light = cv2.cvtColor(picture, cv2.COLOR_BGR2LAB)[..., 0]
    circles = cv2.HoughCircles(
        light,
        cv2.HOUGH_GRADIENT,
        dp=1,
        minDist=0.6 * diameter,
        param1=55,
        param2=max(5, round(0.42 * diameter)),
        minRadius=max(2, round(0.35 * diameter)),
        maxRadius=round(0.6 * diameter),
    )
    if circles is None:
        return []
    # At dp=1 the Hough centres are at the centres of unit accumulator cells.
    x, y = circles[0, :, :2].astype(int).T
    padded = np.pad(blob, 1)
    depth = cv2.distanceTransform(padded, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    keep = depth[y + 1, x + 1] >= 0.22 * diameter
    if not SPLIT_MOST < np.count_nonzero(keep) <= MAX_CLUSTER_BALLS:
        return []
    x, y = x[keep], y[keep]
    radii = circles[0, keep, 2]
    # A circle printed on a solid object can have strong internal edges. Where a proposed ball
    # meets the outside of the cluster, the foreground outline should also follow its arc.
    edge = padded - cv2.erode(padded, np.ones((3, 3), np.uint8))
    edge_y, edge_x = np.nonzero(edge)
    distances = np.hypot(edge_x[:, None] - (x + 1), edge_y[:, None] - (y + 1))
    nearest = np.argmin(distances, axis=1)
    follows_arc = np.abs(distances[np.arange(len(nearest)), nearest] - radii[nearest]) <= 0.11 * diameter
    exposed = np.bincount(nearest, minlength=len(x))
    supported = np.bincount(nearest[follows_arc], minlength=len(x))
    if np.any((exposed >= 0.3 * diameter) & (supported < exposed / 3)):
        return []
    cores = np.zeros_like(depth, dtype=np.uint8)
    cores[y + 1, x + 1] = 1
    return split_at_cores(padded, cores)


def triangular_rack_parts(
    blob: np.ndarray, picture: Frame, smallest: float, largest: float, contrast: float
) -> list[np.ndarray]:
    """Split a compact five-row rack only when its outline and individual ball colours support the fit."""
    _, triangle = cv2.minEnclosingTriangle(cv2.findNonZero(blob))
    vertices = triangle.reshape(3, 2)
    span = RACK_ROWS - 1
    # Move the tangent triangle in by one ball radius to get the three corner centres.
    middle = vertices.mean(axis=0)
    a, b, c = middle + (vertices - middle) * span / (span + np.sqrt(3))
    step, diagonal = (b - a) / span, (c - a) / span
    transform = np.column_stack((step, (2 * diagonal - step) / np.sqrt(3)))
    major, minor = np.linalg.svd(transform, compute_uv=False)
    if major > 1.5 * minor or not smallest <= np.sqrt(major * minor) <= largest:
        return []

    centres = np.array([a + j * step + k * diagonal for j in range(RACK_ROWS) for k in range(RACK_ROWS - j)])
    pixels = np.stack(np.indices(blob.shape)[::-1], axis=-1)
    inverse = np.linalg.inv(transform)
    distances = np.linalg.norm((pixels[..., None, :] - centres) @ inverse.T, axis=-1)
    foreground = blob > 0
    discs = distances <= 0.55
    outline = discs.any(axis=-1)
    if np.count_nonzero(outline & foreground) < 0.88 * np.count_nonzero(outline | foreground):
        return []
    if np.any((discs & foreground[..., None]).sum(axis=(0, 1)) < 0.75 * discs.sum(axis=(0, 1))):
        return []

    cores = (distances <= 0.3) & foreground[..., None]
    if not cores.any(axis=(0, 1)).all():
        return []
    lab = cv2.cvtColor(picture, cv2.COLOR_BGR2LAB)
    colours = np.array([np.median(lab[core], axis=0) for core in np.moveaxis(cores, -1, 0)])
    neighbours = np.isclose(np.linalg.norm((centres[:, None] - centres) @ inverse.T, axis=-1), 1)
    changes = np.linalg.norm(colours[:, None] - colours, axis=-1)
    if not (neighbours & (changes >= contrast)).any(axis=1).all():
        return []

    nearest = np.argmin(distances, axis=-1)
    return [
        np.pad((foreground & (nearest == i) & (distances[..., i] <= 0.6)).astype(np.uint8), 1)
        for i in range(RACK_BALLS)
    ]


def streak(
    pixels: np.ndarray, area: int, width: float, *, mask: np.ndarray | None = None
) -> np.ndarray | None:
    """Which way a blob runs (a unit vector), if it is a ball's streak, else None. `pixels` (shape (k, 2), x
    and y) are the blob's, `area` how many there are and `width` a ball's width in this picture."""
    points = pixels.astype(np.float64)
    points -= points.mean(axis=0)
    _, axes = np.linalg.eigh(points.T @ points)
    along, across = axes[:, 1], axes[:, 0]  # eigh sorts them shortest way first
    along_positions = points @ along
    length = float(np.ptp(along_positions)) + 1
    breadth = float(np.ptp(points @ across)) + 1
    if (
        STREAK_ACROSS[0] * width <= breadth <= STREAK_ACROSS[1] * width
        and length <= STREAK_LONGEST * width
        and area >= STREAK_FILL * length * breadth
    ):
        if mask is not None:
            # Before splitting a compact blob, distinguish a continuous smear from two
            # balls touching. Their connection is narrower than either ball.
            if length < max(1.65 * breadth, 1.3 * width) or area < 0.75 * width**2:
                return None
            distance = cv2.distanceTransform(
                cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.DIST_L2, 5
            )[1:-1, 1:-1]
            depth = distance[mask > 0]
            middle = np.abs(along_positions) <= 0.75
            if not middle.any() or depth[middle].max() < 0.8 * depth.max():
                return None
        return along
    return None


def along_cue(foreground: np.ndarray, centres: np.ndarray, widths: np.ndarray, smallest: float) -> np.ndarray:
    """Find ball candidates centred on a long foreground edge, including a shaft crossing a rail."""
    edges = cv2.Canny(foreground, 50, 100)
    segments = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180,
        max(1, round(2 * smallest)),
        # HoughLinesP measures along the horizontal or vertical axis. Check the actual length below.
        minLineLength=max(1, round(CUE_LINE_LENGTH * smallest / np.sqrt(2))),
        maxLineGap=max(1, round(CUE_LINE_GAP * smallest)),
    )
    if segments is None:
        return np.zeros(len(centres), dtype=bool)
    segments = segments.reshape(-1, 2, 2)
    vectors = segments[:, 1] - segments[:, 0]
    lengths = np.linalg.norm(vectors, axis=1)
    long = lengths >= CUE_LINE_LENGTH * smallest
    starts = segments[long, 0]
    vectors, lengths = vectors[long], lengths[long]
    along = vectors / lengths[:, None]
    across = along[:, [1, 0]] * [-1, 1]
    offsets = centres[:, None, :] - starts
    projection = np.sum(offsets * along, axis=2)
    distance = np.abs(np.sum(offsets * across, axis=2))
    matches = (projection >= 0) & (projection <= lengths) & (distance <= CUE_LINE_DISTANCE * widths[:, None])
    cue = np.zeros(len(centres), dtype=bool)
    for k in np.flatnonzero(matches.any(axis=0)):
        # A shaft has a narrow strip of foreground consistently on the same side of its edge.
        # A line through a row of balls can pick up foreground on opposite sides in different places.
        offsets = smallest * np.array([-1.25, -0.5, 0.5, 1.25])
        points = np.linspace(starts[k], starts[k] + vectors[k], round(lengths[k]))
        xs, ys = np.rint(points[:, None] + offsets[:, None] * across[k]).astype(int).transpose(2, 0, 1)
        fill = (
            foreground[ys.clip(0, foreground.shape[0] - 1), xs.clip(0, foreground.shape[1] - 1)] > 0
        ).mean(axis=0)
        if abs(fill[1] - fill[2]) >= CUE_SHAFT_FILL and max(fill[0], fill[3]) < CUE_SHAFT_FILL:
            cue |= matches[:, k]
    return cue


def hand_opening(smallest: float) -> np.ndarray:
    """The narrowest opening that removes a cue shaft from a reaching hand."""
    breadth = 2 * max(1, round(smallest / 2)) + 1
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (breadth, breadth))


def reaching_arms(
    foreground: np.ndarray, table: TableArea, opening: np.ndarray, smallest: float
) -> list[np.ndarray]:
    """Find foreground shapes with substantial areas over the cloth and beyond a cushion."""
    mask = cv2.bitwise_and(foreground, table.hand_search)
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    # A thin cue can meet the area checks along its length. Find the broad parts first,
    # then recover nearby fingers without extending the outline along an entire shaft.
    broad = cv2.morphologyEx(closed, cv2.MORPH_OPEN, opening)
    reach = 2 * opening.shape[0] - 1
    finger_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach))
    hand_mask = cv2.bitwise_and(closed, cv2.dilate(broad, finger_kernel))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(hand_mask)
    scale = smallest**2
    arms = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area < 3 * scale:
            continue
        region = np.s_[y : y + h, x : x + w]
        component = labels[region] == i
        inside = table.from_edge[region] >= 0.8 * smallest
        if (
            np.count_nonzero(component & (table.mask[region] > 0)) >= 1.5 * scale
            and np.count_nonzero(component & inside & (broad[region] > 0)) >= 0.5 * scale
            and np.count_nonzero(component & table.hand_outside[region]) >= 0.8 * scale
        ):
            outline = cv2.findContours(
                component.astype(np.uint8),
                cv2.RETR_EXTERNAL,
                cv2.CHAIN_APPROX_SIMPLE,
                offset=(int(x), int(y)),
            )[0]
            arms.extend(outline)
    return arms


def find_balls(
    frame: Frame,
    s: ShotSettings,
    table: TableArea | None = None,
    ball_width: float = 0.0,
    *,
    local_scale: np.ndarray | None = None,
) -> Balls:
    """The balls on the cloth in one camera picture. `table` is the table locked in place (table_area.py);
    without it, or when it was learnt on a picture of another size, the table is the largest patch of cloth
    in this picture. Streaks are measured against the balls found in it, or against `ball_width` (pixels in
    the small picture) when it has none. With `local_scale`, the diameter limits and the relative
    sizes of touching pieces account for the local magnification at each blob in the small picture."""
    small = shrink(frame, s.width)
    if local_scale is not None and local_scale.shape != small.shape[:2]:
        raise ValueError("the local ball scale must fit the detection image")
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    if table is None or not table.fits(small):
        table = TableArea.of_frame(hsv, s)
        if table is None:
            return NO_BALLS
    cloth_width = table.box[2]
    foreground = None
    if table.search is not None:
        # Whatever lies on the table: what differs from the empty table, its centre on the playing surface.
        foreground = differs(small, table, s, across_rails=True)
        if foreground is None:
            return Balls(NO_BALLS.centres, 0.0, picture_width=small.shape[1])
        holes = cv2.bitwise_and(foreground, table.search)
        near_edge = table.centres == 0
    else:
        # Whatever lies on the table and stands out from the cloth around it, away from the cloth's edge.
        holes = cv2.bitwise_and(table.mask, stands_out(small, table.mask, s))
        near_edge = table.from_edge < s.edge * cloth_width
    # Closing fills in balls whose colour is partly close to the cloth's (a blue ball on blue cloth).
    kernel = np.ones((3, 3), np.uint8)
    raw = holes
    holes = cv2.morphologyEx(cv2.morphologyEx(raw, cv2.MORPH_CLOSE, kernel), cv2.MORPH_OPEN, kernel)
    count, labels, stats, centroids = cv2.connectedComponentsWithStats(holes)
    smallest, largest = s.ball_min * cloth_width, s.ball_max * cloth_width
    pocket_min = min(s.pocket_ball_min * cloth_width, largest)

    def ball_like(
        bw: float, bh: float, area: int, scale: float, cushion_blob: np.ndarray | None = None
    ) -> bool:
        width = np.sqrt(4 * area / np.pi) / scale  # equal-area diameter at the reference scale
        if not smallest <= width <= largest:
            return False
        if cushion_blob is not None and area < s.roundness * bw * bh:
            # A ball stretched diagonally near a cushion can leave the corners of its upright box empty.
            _, (bw, bh), degrees = cv2.minAreaRect(cv2.findNonZero(cushion_blob))
            angle = np.deg2rad(degrees)
            # The box encloses pixel centres. Include the span of one square pixel along each rotated axis.
            pixel = abs(np.cos(angle)) + abs(np.sin(angle))
            bw, bh = bw + pixel, bh + pixel
        return max(bw, bh) <= s.aspect * min(bw, bh) and area >= s.roundness * bw * bh

    def pocket_size_ok(x: int, y: int, mask: np.ndarray, width: float) -> bool:
        if width >= pocket_min or table.pocket_area is None:
            return True
        ys, xs = np.nonzero(mask)
        return not table.pocket_area[y + ys, x + xs].all()

    def checked_cluster_parts(
        candidates: list[np.ndarray], scale: float, usual: float, cluster_area: int
    ) -> list[np.ndarray]:
        parts = []
        covered = 0
        for part in candidates:
            area = int(part.sum())
            part_width = np.sqrt(4 * area / np.pi) / scale
            if ball_like(*cv2.boundingRect(part)[2:], area, scale) and (
                not usual or abs(part_width / usual - 1) <= SPLIT_PIECE
            ):
                parts.append(part)
                covered += area
        if len(parts) != len(candidates) and (
            len(candidates) <= SPLIT_MOST or covered < MIN_CLUSTER_COVERAGE * cluster_area
        ):
            return []
        return parts

    # Each blob's pixels (a mask over its box) and box, then the balls among them.
    blobs = []
    for i in range(1, count):
        bx, by, bw, bh, area = stats[i]
        x, y = (round(value) for value in centroids[i])
        region = np.s_[by : by + bh, bx : bx + bw]
        if near_edge[y, x]:
            continue
        mask = (labels[region] == i).astype(np.uint8)
        if table.pocket_margin is not None and table.pocket_margin[y, x]:
            # Reflections can brighten an exposed pocket edge enough to look round. In the pocket
            # beyond the playing surface, require a darkening or a stronger change in colour.
            rows = slice(max(0, y - 1), y + 2)
            columns = slice(max(0, x - 1), x + 2)
            current = cv2.cvtColor(small[rows, columns], cv2.COLOR_BGR2LAB)
            change = np.median(current - table.empty_lab[rows, columns], axis=(0, 1))
            if change[0] > -s.differ and np.linalg.norm(change[1:]) < 2 * s.differ:
                continue
        scale = 1.0 if local_scale is None else float(local_scale[y, x])
        width = np.sqrt(4 * area / np.pi)
        reference_width = width / scale
        cushion_blob = mask if table.from_edge[y, x] <= width else None
        ok = ball_like(bw, bh, area, scale, cushion_blob)
        if ok and not pocket_size_ok(bx, by, mask, reference_width):
            continue
        parts = []
        if np.sqrt(2) * smallest <= reference_width <= np.sqrt(SPLIT_MOST) * largest:
            parts = touching_balls(cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT))
            if not 2 <= len(parts) <= SPLIT_MOST or not all(
                ball_like(*cv2.boundingRect(part)[2:], int(part.sum()), scale) for part in parts
            ):
                parts = []
        if ok and not parts and table.empty_lab is not None:
            if not has_local_contrast(small, table.empty_lab, labels, i, (bx, by, bw, bh), s.differ):
                continue
        blobs.append((bx, by, mask, reference_width, ok, parts, scale))
    single = [width for _, _, _, width, ok, parts, _ in blobs if ok and not parts]
    fallback = ball_width if local_scale is None else 0.0
    usual = float(np.median(single)) if single else fallback
    occlusions = []
    arm_mask = None
    if foreground is not None and blobs:
        opening = hand_opening(smallest)
        occlusions = reaching_arms(foreground, table, opening, smallest)
        if occlusions:
            arm_mask = cv2.drawContours(np.zeros_like(holes), occlusions, -1, 1, cv2.FILLED)
    balls, others = [], []
    streaks, directions = [], []
    for bx, by, mask, width, ok, parts, scale in blobs:
        # A short blur can have two distance-transform peaks from pixel sampling,
        # so check its shape before accepting the split or calling it round.
        height, length = sorted(mask.shape)
        blurred = False
        if len(parts) < 3 and usual and 1.5 * height <= length <= 3 * usual * scale:
            ys, xs = np.nonzero(mask)
            x, y = bx + xs.mean(), by + ys.mean()
            local_width = usual * scale
            # Perspective stretches even stationary balls close to the cushion.
            if table.from_edge[round(y), round(x)] > local_width:
                direction = streak(np.column_stack((xs, ys)), len(xs), local_width, mask=mask)
                if direction is not None:
                    streaks.append((x, y))
                    directions.append(direction)
                    blurred = True
        part_size = usual
        if not parts:
            bh, bw = mask.shape
            region = np.s_[by : by + bh, bx : bx + bw]
            cluster_area = int(mask.sum())
            cluster = (
                max(np.sqrt(2) * smallest, 1.35 * usual)
                <= width
                <= np.sqrt(MAX_CLUSTER_BALLS) * (usual * (1 + SPLIT_PIECE) if usual else largest)
            )
            if cluster:
                candidates = crowded_balls(mask, raw[region], small[region], smallest * scale, usual * scale)
                parts = checked_cluster_parts(candidates, scale, usual, cluster_area)
            compact = table.empty_lab is not None and max(bh, bw) <= s.aspect * min(bh, bw)
            if (
                compact
                and len(parts) < RACK_BALLS
                and np.sqrt(RACK_BALLS / 2) * smallest <= width <= np.sqrt(RACK_BALLS) * largest
            ):
                # The rack supplies its own ball spacing. A separate detection can have a different size.
                candidates = triangular_rack_parts(
                    mask, small[region], smallest * scale, largest * scale, s.differ
                )
                rack = checked_cluster_parts(candidates, scale, 0.0, cluster_area)
                if len(rack) > len(parts):
                    parts = rack
                    part_size = 0.0
            # Use the geometric middle of the allowed size range if all the balls are in clusters.
            expected_ball = usual or np.sqrt(smallest * largest)
            if cluster and not parts and compact and width >= np.sqrt(SPLIT_MOST + 1) * expected_ball:
                candidates = round_cluster_parts(mask, small[region], expected_ball * scale)
                parts = checked_cluster_parts(candidates, scale, expected_ball, cluster_area)
        if parts:
            kept_parts = []
            for part in parts:
                part_width = np.sqrt(4 * int(part.sum()) / np.pi) / scale
                if pocket_size_ok(bx - 1, by - 1, part, part_width):
                    kept_parts.append((part, part_width))
            if not part_size or all(
                abs(part_width / part_size - 1) <= SPLIT_PIECE for _, part_width in kept_parts
            ):
                balls.extend((bx - 1, by - 1, part, blurred) for part, _ in kept_parts)
                continue
        if ok:
            balls.append((bx, by, mask, blurred))
            continue
        before_recovery = len(balls)
        if arm_mask is not None and width > largest:
            # A cue or a finger can bridge a visible ball to a large hand blob. Remove thin
            # connections and validate each isolated part instead of splitting the hand into balls.
            bh, bw = mask.shape
            if np.any(arm_mask[by : by + bh, bx : bx + bw] & mask):
                separated = cv2.morphologyEx(
                    mask, cv2.MORPH_OPEN, opening, borderType=cv2.BORDER_CONSTANT, borderValue=0
                )
                count, pieces, stats, piece_centres = cv2.connectedComponentsWithStats(separated)
                for i in range(1, count):
                    x, y = np.rint(piece_centres[i]).astype(int) + [bx, by]
                    px, py, pw, ph, area = stats[i]
                    piece_width = np.sqrt(4 * area / np.pi) / scale
                    if near_edge[y, x] or (usual and abs(piece_width / usual - 1) > SPLIT_PIECE):
                        continue
                    part = (pieces[py : py + ph, px : px + pw] == i).astype(np.uint8)
                    if ball_like(pw, ph, area, scale) and pocket_size_ok(bx + px, by + py, part, piece_width):
                        balls.append((bx + px, by + py, part, blurred))
        if (
            not blurred
            and len(balls) == before_recovery
            and max(mask.shape) <= STREAK_LONGEST * largest * scale
        ):
            others.append((bx, by, mask))  # maybe a ball's streak
    centres, widths, white, pigments = [], [], [], []
    blurred_hits = np.array([hit for _, _, _, hit in balls], dtype=bool)
    for bx, by, mask, _ in balls:
        ys, xs = np.nonzero(mask)
        centres.append((bx + xs.mean(), by + ys.mean()))
        widths.append(float(np.sqrt(4 * len(xs) / np.pi)))
        core = (xs - xs.mean()) ** 2 + (ys - ys.mean()) ** 2 <= (CUE_CORE * widths[-1]) ** 2
        pixels = small[by + ys, bx + xs]
        surface, cue_centre = white_surface(pixels, core)
        # The dimmest RGB channel gives the original brightness-weighted neutral
        # score. It can still seed a tentative track when only part is white.
        low = pixels.min(axis=1)
        neutral = low.mean() / 255
        white.append(max(neutral, (float(surface.mean()) + cue_centre) / 2))
        # Ignore white patches, highlights and low-chroma shadows. Normalising the remaining
        # pixels by their channel range makes their hue less dependent on lighting.
        chroma = pixels.max(axis=1) - low
        coloured = (chroma >= 40) & ~surface
        pigments.append(
            np.median((pixels[coloured] - low[coloured, None]) / chroma[coloured, None], axis=0)
            if coloured.sum() >= 0.2 * len(pixels)
            else (np.nan, np.nan, np.nan)
        )
    centres = np.array(centres).reshape(-1, 2)
    widths = np.array(widths)
    white = np.array(white)
    pigments = np.array(pigments).reshape(-1, 3)
    if foreground is not None and len(centres):
        keep = ~along_cue(foreground, centres, widths, smallest)
        centres, widths, white, pigments = centres[keep], widths[keep], white[keep], pigments[keep]
        blurred_hits = blurred_hits[keep]
    usual = float(np.median(widths)) if len(widths) else 0.0
    near_occlusion = frozenset(
        i
        for i, centre in enumerate(centres)
        if any(
            cv2.pointPolygonTest(outline, tuple(centre), True) >= -usual * HAND_NEAR for outline in occlusions
        )
    )
    for bx, by, mask in others if usual or ball_width else ():
        ys, xs = np.nonzero(mask)
        direction = streak(np.column_stack((xs, ys)), len(xs), usual or ball_width)
        if direction is not None:
            streaks.append((bx + xs.mean(), by + ys.mean()))
            directions.append(direction)
    in_pocket_zone = frozenset()
    if table.pocket_zone is not None:
        x, y = np.rint(centres).astype(int).T
        in_pocket_zone = frozenset(np.flatnonzero(table.pocket_zone[y, x]).tolist())
    blocked_pockets = None
    if table.search is not None:
        blocked_pockets = frozenset(
            i
            for i, (x, y, radius) in enumerate(table.pockets)
            if any(
                cv2.pointPolygonTest(outline, (x, y), True) >= -radius - smallest for outline in occlusions
            )
        )
    return Balls(
        centres,
        usual,
        white,
        hsv.shape[1],
        np.array(streaks).reshape(-1, 2),
        np.array(directions).reshape(-1, 2),
        near_occlusion=near_occlusion,
        in_pocket_zone=in_pocket_zone,
        diameters=widths,
        pigments=pigments,
        blurred=frozenset(np.flatnonzero(blurred_hits)),
        blocked_pockets=blocked_pockets,
    )


def mutual_ball_matches(now: Balls, before: Balls) -> Iterator[tuple[int, int, float]]:
    """Yield each pair of mutual nearest neighbours and their separation in pixels."""
    if not len(now) or not len(before):
        return
    dist = np.linalg.norm(now.centres[:, None, :] - before.centres[None, :, :], axis=2)
    nearest_now = dist.argmin(axis=0)
    for i, j in enumerate(dist.argmin(axis=1)):
        if nearest_now[j] == i:
            yield i, int(j), float(dist[i, j])


def moved_balls(now: Balls, before: Balls, move: float, *, include_handling: bool = False) -> set[int]:
    """Indexes of the balls in `now` that moved since `before`: matched with their nearest ball (each the
    other's nearest, at most MAX_JUMP ball widths away) and at least `move` ball widths from it.
    Either sighting next to a reaching hand could be part of a placement. Movement confined to a pocket
    zone is ignored because glare can shift a detection there."""
    width = now.width
    return {
        i
        for i, j, distance in mutual_ball_matches(now, before)
        if move * width <= distance <= MAX_JUMP * width
        and (include_handling or (i not in now.near_occlusion and j not in before.near_occlusion))
        and (i not in now.in_pocket_zone or j not in before.in_pocket_zone)
    }


def distance_from_spots(now: Balls, spots: list[np.ndarray]) -> np.ndarray:
    """Distance from each ball to the nearest earlier spot, in ball widths."""
    spots = [points for points in spots if len(points)]
    if not len(now) or not spots:
        return np.full(len(now), np.inf)
    dist = np.linalg.norm(now.centres[:, None, :] - np.concatenate(spots)[None, :, :], axis=2)
    return dist.min(axis=1) / now.width


class BallTracker:
    """Finds the balls in each frame and counts the ones that moved."""

    def __init__(self, settings: ShotSettings, table: TableLock | None = None):
        self.settings = settings
        self.table = table or TableLock(settings)
        # Each recent picture: its time, its balls and where the balls that did not move in it lay.
        self._recent: collections.deque[tuple[float, Balls, np.ndarray]] = collections.deque()
        self._handled: collections.deque[tuple[float, np.ndarray]] = collections.deque()
        self._ball_width = 0.0  # in the last picture with balls, for the streaks in one without

    def reset(self) -> None:
        """Forget the recent pictures (the table stays locked)."""
        self._recent.clear()
        self._handled.clear()

    def rack_before(self, t: float) -> Balls:
        """Find the last consistently visible rack before motion starts."""
        earlier = [(time, balls) for time, balls, _ in self._recent if time < t]
        recent = [balls for time, balls in earlier if time >= t - self.settings.gap]
        if len(recent) < 3:
            recent = [balls for _, balls in earlier[-3:]]
        needed = min(3, len(recent))
        consecutive = 0
        rack = NO_BALLS
        for balls in recent:
            centres = packed_rack(balls)
            consecutive = consecutive + 1 if len(centres) else 0
            if consecutive >= needed:
                rack = Balls(centres, balls.width)
        return rack

    def with_handling(self, t: float, balls: Balls, previous: Balls, comparison: Balls) -> Balls:
        """A ball appearing by a hand can keep rolling or bump another ball after release."""
        handled = self._handled
        while handled and t - handled[0][0] > HAND_MEMORY:
            handled.popleft()
        released = set(balls.near_occlusion)
        if released:
            # One earlier ball can explain only one current ball, even in a tight cluster.
            released.difference_update(
                i
                for i, _, distance in mutual_ball_matches(balls, previous)
                if distance < HAND_EXISTING_BALL * balls.width
            )
        distances = distance_from_spots(balls, [positions for _, positions in handled])
        continued = set(np.flatnonzero(distances < HAND_CONTACT).tolist())
        if continued:
            movement = moved_balls(balls, previous, self.settings.move, include_handling=True)
            movement |= moved_balls(balls, comparison, self.settings.move, include_handling=True)
            released |= continued & movement
        if released:
            handled.append((t, balls.centres[sorted(released)]))
            balls = replace(balls, near_occlusion=balls.near_occlusion | released)
        return balls

    def measure(self, t: float, frame: Frame) -> tuple[Balls, int | None]:
        """The balls in `frame` and how many of them moved; None until there are `gap` + `jitter` seconds
        of pictures to compare with (at the start, and after a gap in the frames).

        A ball lying still can be found a few pixels off from frame to frame (a shadow beside it that counts
        as cloth in one frame and not in the next), which looks like a move. It jumps back and forth between
        the same few spots, though, while a rolling ball leaves its spots behind. So a ball counts as moving
        only if it is also `move` ball widths from every spot a still ball was found on in the `jitter`
        seconds before `gap` ago. Only still balls' spots: a ball rolling slowly along the line another ball
        rolled along a moment before would otherwise sit on one of its spots in every frame."""
        s = self.settings
        recent = self._recent
        if recent and t - recent[-1][0] > MAX_FRAME_GAP:
            self.reset()  # the camera was away: older pictures don't compare
        small = shrink(frame, s.width)
        balls = find_balls(small, s, self.table.update(t, small), self._ball_width)
        if balls.width:
            self._ball_width = balls.width
        # Keep the newest picture that is at least `gap` + `jitter` old, and everything after it.
        while len(recent) > 1 and recent[1][0] <= t - s.gap - s.jitter:
            recent.popleft()
        older = [(b, still) for tb, b, still in recent if tb <= t - s.gap]  # oldest first, the last `gap` ago
        if recent and (balls.near_occlusion or self._handled):
            comparison = older[-1][0] if older else NO_BALLS
            balls = self.with_handling(t, balls, recent[-1][1], comparison)
        moved = None
        moving = None
        if recent and recent[0][0] <= t - s.gap - s.jitter:
            moved = moved_balls(balls, recent[-1][1], s.move)  # since the last frame
            moved |= moved_balls(balls, older[-1][0], s.move)  # since `gap` ago
            moving = moved
            if moved and s.jitter > 0:
                resting = distance_from_spots(balls, [still for _, still in older])
                moved = {i for i in moved if resting[i] >= s.move}
                # Withhold small shifts near a resting position from the shot detector. Keep
                # tentative movement out of the resting history so a slow roll can clear that area.
                moving = {i for i in moved if resting[i] >= RESTING_BALL_RADIUS}
        still = np.delete(balls.centres, sorted(moved or ()), axis=0)
        recent.append((t, balls, still))
        return balls, None if moving is None else len(moving)


class ShotDetector:
    """Feed it every table frame with `update`; it returns a `Shot` once a shot has ended."""

    def __init__(self, settings: ShotSettings | None = None, table: TableLock | None = None):
        """`table` keeps the table locked in place (and in which file); by default it is learnt from the
        first frames and kept in memory only."""
        self.settings = settings or ShotSettings()
        self._tracker = BallTracker(self.settings, table)
        self._start: float | None = None  # first frame with a moving ball of the shot under way
        self._last_motion = 0.0  # last frame with a moving ball of the shot under way
        self._rack = NO_BALLS
        self._is_break = False
        self.found = NO_BALLS  # the balls in the last frame (for the trails, see trails.py)
        self.balls = 0  # balls found in the last frame, for tuning (shown in /api/status)
        self.moving_balls = 0  # balls that moved in the last frame, for tuning

    @property
    def table(self) -> TableLock:
        return self._tracker.table

    @property
    def moving(self) -> bool:
        """Whether a shot (or other ball movement) is under way."""
        return self._start is not None

    def update(self, t: float, frame: Frame) -> Shot | None:
        balls, moved = self._tracker.measure(t, frame)
        self.found = balls
        self.balls = len(balls)
        if moved is None:  # nothing to compare with: start afresh
            self._start = None
            self.moving_balls = 0
            return None
        self.moving_balls = moved
        s = self.settings
        if moved:
            if self._start is None:
                self._start = t
                self._rack = self._tracker.rack_before(t)
                self._is_break = False
            if len(self._rack) and not self._is_break:
                # The cue ball may travel for several frames before reaching the rack.
                self._is_break = bool(moved_balls(balls, self._rack, max(s.move, RESTING_BALL_RADIUS)))
            self._last_motion = t
            return None
        if self._start is None or t - self._last_motion < s.still:
            return None
        shot = Shot(self._start, self._last_motion, is_break=self._is_break)
        self._start = None
        return shot if s.shortest <= shot.duration <= s.longest else None
