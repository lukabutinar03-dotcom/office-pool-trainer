"""Small image helpers: crop and rotate a camera image, and compress frames for the replay buffer."""

from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np

Frame = np.ndarray
Transform = Callable[[Frame], Frame]

_ROTATIONS = {
    0: None,
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


def parse_crop(text: str) -> tuple[int, int, int, int]:
    """Parse `x,y,w,h` (pixels in the camera image) into a tuple."""
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        raise ValueError(f"crop must be x,y,w,h in pixels, got {text!r}")
    x, y, w, h = (int(p) for p in parts)
    if w == 0 or h == 0:
        raise ValueError("crop width and height must be more than 0")
    return x, y, w, h


# The table camera's 180 degree lens, in pixels of its 1920x1080 image: where the centre of the lens is, and
# how far from it one radian of view angle lands (an "equidistant" fisheye, which most of these lenses roughly
# are). Fitted on 3 December 2026 on a full frame, so that all four cushions come out straight and square.
# The centre is not the middle of the image: it sits about 60 px lower.
LENS_CENTRE = (966.7, 603.7)
LENS_FOCAL = 498.0
LENS_SIZE = (1920, 1080)
# Show the view up to this angle from the centre at most: straight lines need the far edges of a 180 degree
# view stretched without limit. The table, cropped, reaches about 60 degrees.
_MAX_ANGLE = np.radians(65)


def _view_coordinates(px, py, cx, cy, f, strength, cos_t, sin_t, limit):
    # The lens measures angle along a ray. Rotate the ray before projecting into the view.
    dx, dy = px - cx, py - cy
    radius = np.hypot(dx, dy)
    scale = np.sinc(radius / (f * np.pi)) / f
    vx, vy, vz = dx * scale, dy * scale, np.cos(radius / f)
    vy, vz = vy * cos_t + vz * sin_t, vz * cos_t - vy * sin_t
    theta = np.arccos(np.clip(vz, -1, 1))
    r = np.hypot(vx, vy)
    out = f * np.tan(strength * np.minimum(theta, limit)) / strength
    return out * vx / np.where(r > 0, r, 1), out * vy / np.where(r > 0, r, 1), theta


def _straighten_geometry(size, region, strength, focal, tilt, centre):
    width, height = size
    f = focal * width / LENS_SIZE[0]
    cx, cy = centre[0] * width / LENS_SIZE[0], centre[1] * height / LENS_SIZE[1]
    x, y, w, h = region if region is not None else (0, 0, width, height)
    cos_t, sin_t = np.cos(np.radians(tilt)), -np.sin(np.radians(tilt))

    def edge(px, py):
        return _view_coordinates(px, py, cx, cy, f, strength, cos_t, sin_t, _MAX_ANGLE)

    left, right = edge(x, cy)[0], edge(x + w - 1, cy)[0]
    top, bottom = edge(cx, y)[1], edge(cx, y + h - 1)[1]
    return f, cx, cy, cos_t, sin_t, left, right, top, bottom


def straightened_points(size, region, strength, focal, tilt, centre, x, y):
    """Project original pixel centres into the unrotated output of `straighten_maps`.

    X and Y may be arrays. Directions behind the view are mapped outside the picture.
    """
    f, cx, cy, cos_t, sin_t, left, _, top, _ = _straighten_geometry(
        size, region, strength, focal, tilt, centre
    )
    vx, vy, theta = _view_coordinates(x, y, cx, cy, f, strength, cos_t, sin_t, np.pi / 2)
    return np.where(theta < np.pi / 2, vx - left, -1e5), np.where(theta < np.pi / 2, vy - top, -1e5)


def straighten_maps(
    size: tuple[int, int],
    region: tuple[int, int, int, int] | None = None,
    strength: float = 1.0,
    focal: float = LENS_FOCAL,
    tilt: float = 0.0,
    centre: tuple[float, float] = LENS_CENTRE,
) -> tuple[np.ndarray, np.ndarray]:
    """Maps for `cv2.remap` that take the fisheye curve out of a camera image of `size` (width, height).

    `region` (x, y, w, h in camera pixels, as `--crop`; default the whole image) is the part to show: the
    straightened picture reaches as far as the middle of each of its sides, up to 65 degrees from the
    centre. `strength` 1 makes straight lines straight; less keeps some of the curve, which also stretches
    the edges less (0.5 is a "stereographic" view, where balls stay round). `focal` and `centre` are for
    the 1920x1080 image and are scaled to the real size. `tilt` (degrees) turns the view up or down, for a
    camera that hangs tilted towards one end of the table: more makes the top of the picture wider.
    """
    if not 0 < strength <= 1:
        raise ValueError(f"straighten strength must be more than 0 and at most 1, got {strength}")
    f, cx, cy, cos_t, sin_t, left, right, top, bottom = _straighten_geometry(
        size, region, strength, focal, tilt, centre
    )
    xs, ys = np.meshgrid(
        np.arange(round(right - left) + 1, dtype=np.float32) + np.float32(left),
        np.arange(round(bottom - top) + 1, dtype=np.float32) + np.float32(top),
    )
    # straightened picture -> camera pixel
    r_out = np.hypot(xs, ys)
    theta = np.arctan(r_out * strength / f) / strength
    sin_th = np.divide(np.sin(theta), r_out, out=np.full_like(r_out, 1 / f), where=r_out > 0)
    vx, vy, vz = xs * sin_th, ys * sin_th, np.cos(theta)
    vy, vz = vy * cos_t - vz * sin_t, vz * cos_t + vy * sin_t
    theta = np.arccos(np.clip(vz, -1, 1))
    r = np.hypot(vx, vy)
    scale = np.divide(f * theta, r, out=np.zeros_like(r), where=r > 0)
    map_x, map_y = (vx * scale + cx).astype(np.float32), (vy * scale + cy).astype(np.float32)
    return cv2.convertMaps(map_x, map_y, cv2.CV_16SC2)


def make_transform(
    rotate: int = 0,
    crop: tuple[int, int, int, int] | None = None,
    straighten: float | None = None,
    focal: float = LENS_FOCAL,
    tilt: float = 0.0,
    centre: tuple[float, float] = LENS_CENTRE,
) -> Transform:
    """Build a function that crops (in camera-image pixels) and then rotates clockwise by `rotate` degrees.

    With `straighten` (a strength, see `straighten_maps`) the crop is also taken out of the fisheye curve,
    and the view turned by `tilt` degrees.
    """
    if rotate not in _ROTATIONS:
        raise ValueError(f"rotate must be one of {sorted(_ROTATIONS)}, got {rotate}")
    if straighten is not None:
        straighten_maps((16, 16), None, straighten, focal)  # a bad strength fails now, not later
    code = _ROTATIONS[rotate]
    maps: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}  # per camera image size

    def transform(frame: Frame) -> Frame:
        if straighten is not None:
            size = (frame.shape[1], frame.shape[0])
            if size not in maps:
                maps.clear()
                maps[size] = straighten_maps(size, crop, straighten, focal, tilt, centre)
            frame = cv2.remap(frame, *maps[size], cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        elif crop is not None:
            x, y, w, h = crop
            frame = frame[y : y + h, x : x + w]
        if code is not None:
            frame = cv2.rotate(frame, code)
        return frame

    return transform


def encode(frame: Frame, quality: int) -> Frame | bytes:
    """Compress a frame to JPEG for the buffer. Quality 0 keeps it uncompressed.

    A 1080p frame is about 6 MB raw and about 0.3 MB as JPEG, so 10 s of two cameras fits in well
    under 1 GB instead of several.
    """
    if quality <= 0:
        return frame
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return data.tobytes()


def decode(item: Frame | bytes) -> Frame:
    """Undo `encode`."""
    if isinstance(item, np.ndarray):
        return item
    frame = cv2.imdecode(np.frombuffer(item, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("JPEG decoding failed")
    return frame


def as_jpeg(item: Frame | bytes, quality: int = 85) -> bytes:
    """A buffered frame (see `encode`) as JPEG bytes: as it is if already compressed, else compressed now."""
    if isinstance(item, bytes):
        return item
    return encode(item, max(1, quality))  # type: ignore[return-value]
