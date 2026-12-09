"""Compare the ball detector and virtual-table colours on the same recorded camera images."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from time import perf_counter_ns

import cv2
import numpy as np
from frames import (
    LENS_CENTRE,
    LENS_FOCAL,
    Frame,
    Transform,
    make_transform,
    straighten_maps,
    straightened_points,
)
from game_kinds import GAME_KINDS, GameKind
from layout import ball_layout, measure_pixels
from options import crop_arg, point_arg
from shots import ShotSettings, find_balls, shrink
from table_area import MIN_EMPTY_LIGHTNESS, TableArea, TableLearner, largest_patch

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "frames"
TABLE_CROP = (460, 290, 1040, 740)
# The raw equidistant view stretches a round target less than full straightening. Allow for
# perspective and rasterization of small blobs as well as the lens's tangential stretch.
RAW_ASPECT = 1.8


@dataclass
class Sample:
    name: str
    frame: Frame
    balls: list[tuple[float, float, str | None]]


@dataclass
class Geometry:
    """A detector image and its pixel-centre maps back to the original camera image."""

    transform: Transform
    camera_pixels: np.ndarray
    small_camera_pixels: np.ndarray

    def to_camera(self, centres: np.ndarray) -> np.ndarray:
        if not len(centres):
            return np.empty((0, 2))
        points = centres.astype(np.float32).reshape(-1, 1, 2)
        return cv2.remap(
            self.small_camera_pixels, points, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
        ).reshape(-1, 2)


def geometry(size, args, settings, strength) -> Geometry:
    region = args.crop
    if strength is None:
        x, y, w, h = region
        xs, ys = np.meshgrid(np.arange(x, x + w, dtype=np.float32), np.arange(y, y + h, dtype=np.float32))
    else:
        maps = straighten_maps(size, region, strength, args.lens_focal, args.tilt, args.lens_centre)
        xs, ys = cv2.convertMaps(*maps, cv2.CV_32FC1)
    rotate = make_transform(rotate=args.rotate)
    pixels = rotate(np.dstack((xs, ys)))
    h, w = pixels.shape[:2]
    small = pixels
    if w > settings.width:
        small = cv2.resize(
            pixels, (settings.width, max(1, round(h * settings.width / w))), interpolation=cv2.INTER_LINEAR
        )
    transform = make_transform(args.rotate, region, strength, args.lens_focal, args.tilt, args.lens_centre)
    return Geometry(transform, pixels, small)


def project_full(size, args, full, x, y):
    """Camera pixels to the (possibly rotated) 1.0 presentation image."""
    x, y = straightened_points(size, args.crop, 1.0, args.lens_focal, args.tilt, args.lens_centre, x, y)
    h, w = full.camera_pixels.shape[:2]
    if args.rotate == 90:
        return w - 1 - y, x
    if args.rotate == 180:
        return w - 1 - x, h - 1 - y
    if args.rotate == 270:
        return y, h - 1 - x
    return x, y


def learn_full(empty: list[Frame], settings: ShotSettings, transform: Transform | None = None) -> TableArea:
    learner = TableLearner(settings, seconds=len(empty), step=1)
    area = None
    for i, frame in enumerate(empty):
        area = learner.add(i, shrink(frame if transform is None else transform(frame), settings.width))
    if area is None:
        raise ValueError("the app could not calibrate on the supplied 1.0 empty-table images")
    return area


def detection_projection(area, variant, full, project) -> np.ndarray:
    """Map each pixel centre of a curved detection image into the full detection grid."""
    x, y = project(*np.moveaxis(variant.small_camera_pixels, -1, 0))
    h, w = full.camera_pixels.shape[:2]
    sw, sh = area.size
    return np.dstack(((x + 0.5) * sw / w - 0.5, (y + 0.5) * sh / h - 0.5)).astype(np.float32)


def local_ball_scale(points: np.ndarray, full_width: int, raw_width: int) -> np.ndarray:
    """Convert full-view diameter limits into raw-view limits at every detection pixel."""
    dx, dy = np.gradient(points, axis=(1, 0))
    # The determinant is the local area magnification. Its square root scales equal-area diameters.
    area = np.abs(dx[..., 0] * dy[..., 1] - dx[..., 1] * dy[..., 0])
    valid = np.isfinite(area) & (area > 0) & (np.abs(points).max(axis=-1) < 1e4)
    return np.divide(full_width / raw_width, np.sqrt(area), out=np.ones_like(area), where=valid)


def curved_calibration(empty, settings, area, variant, points) -> TableArea:
    """Project the same physical detector masks and calibrate the background in this image space."""
    outline_mask = np.zeros_like(area.mask)
    cv2.drawContours(outline_mask, [area.outline], -1, 255, -1)
    outline, search, centres, pocket_area, pocket_margin, pocket_zone = (
        cv2.remap(mask, points, None, cv2.INTER_NEAREST)
        for mask in (
            outline_mask,
            area.search,
            area.centres,
            area.pocket_area.astype(np.uint8),
            area.pocket_margin.astype(np.uint8),
            area.pocket_zone.astype(np.uint8),
        )
    )
    contour = largest_patch(outline)
    if contour is None or not search[::2, ::2].any():
        raise ValueError("the projected table masks are empty")
    small = [shrink(variant.transform(frame), settings.width) for frame in empty]
    reference = np.median(np.stack(small), axis=0).astype(np.uint8)
    table = TableArea(contour, (reference.shape[1], reference.shape[0]), surface=True)
    table.mask[pocket_area > 0] = 0
    table.from_edge = cv2.distanceTransform(table.mask, cv2.DIST_L2, 3)
    table.set_reference(reference, search, centres, pocket_area > 0, pocket_margin > 0, pocket_zone > 0)
    if table.empty_lightness < MIN_EMPTY_LIGHTNESS:
        raise ValueError("the empty-table images are too dark in a curved variant")
    return table


def original_colour(raw, projected_pixels, camera_pixels, _frame, x, y, radius):
    """Select original pixel centres inside the very same full-view sampling circle."""
    h, w = camera_pixels.shape[:2]
    # The inverse map over the circle's bounding box bounds the original sampling region.
    patch = camera_pixels[
        max(0, int(np.floor(y - radius))) : min(h, int(np.ceil(y + radius)) + 1),
        max(0, int(np.floor(x - radius))) : min(w, int(np.ceil(x + radius)) + 1),
    ]
    if not patch.size:
        return np.zeros(3), 0.0, 0.0
    x0, y0 = np.floor(patch.min(axis=(0, 1))).astype(int) - 1
    x1, y1 = np.ceil(patch.max(axis=(0, 1))).astype(int) + 2
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(raw.shape[1], x1), min(raw.shape[0], y1)
    px, py = np.moveaxis(projected_pixels[y0:y1, x0:x1], -1, 0)
    distance = (px - x) ** 2 + (py - y) ** 2
    inside = distance <= radius**2
    inside &= (0 <= px) & (px <= w - 1) & (0 <= py) & (py <= h - 1)
    return measure_pixels(raw[y0:y1, x0:x1][inside], distance[inside], radius)


def score(expected, points, labels, radius) -> dict:
    """Pair positions one-to-one within the tolerance, preferring nearby candidates and maximizing matches."""
    truth = np.asarray([ball[:2] for ball in expected]).reshape(-1, 2)
    distances = np.linalg.norm(truth[:, None] - points[None, :], axis=2)
    nearest = np.argsort(distances, axis=1, kind="stable")
    owners = {}

    def pair(i, visited):
        for j in nearest[i]:
            if distances[i, j] > radius:
                break
            if j in visited:
                continue
            visited.add(j)
            if j not in owners or pair(owners[j], visited):
                owners[j] = i
                return True
        return False

    for i in np.argsort(distances.min(axis=1), kind="stable") if len(points) else ():
        pair(i, set())
    matched = set(owners.values())
    wrong = [
        {"expected": expected[i], "found": labels[j]}
        for j, i in sorted(owners.items())
        if expected[i][2] is not None and expected[i][2] != labels[j]
    ]
    return {
        "missed": [ball for i, ball in enumerate(expected) if i not in matched],
        "phantom": [point.tolist() for j, point in enumerate(points) if j not in owners],
        "wrong_labels": wrong,
        "label_matches": sum(expected[i][2] is not None for i in matched),
    }


def evaluate(samples, repeats, radius, variants) -> dict:
    """Time each variant with warmed maps and rotate the run order across repeats and frames."""
    results = {name: {"frames": []} for name, _, _ in variants}
    for index, sample in enumerate(samples):
        for repeat in range(repeats + 1):
            offset = (index + repeat) % len(variants)
            for name, process, to_camera in variants[offset:] + variants[:offset]:
                start = perf_counter_ns()
                balls, labels = process(sample.frame)
                elapsed = (perf_counter_ns() - start) / 1e6
                row = results[name]
                if repeat:
                    frame = row["frames"][-1]
                    frame["ms"].append(elapsed)
                else:
                    points = to_camera(balls.centres)
                    frame = score(sample.balls, points, labels, radius)
                    row["frames"].append({"name": sample.name, **frame, "ms": []})
    for row in results.values():
        times = [elapsed for frame in row["frames"] for elapsed in frame["ms"]]
        row["summary"] = {
            **{
                metric: sum(len(f[metric]) for f in row["frames"])
                for metric in ("missed", "phantom", "wrong_labels")
            },
            "label_matches": sum(f["label_matches"] for f in row["frames"]),
            "p50_ms": round(float(np.median(times)), 3),
            "p95_ms": round(float(np.percentile(times, 95)), 3),
        }
    return results


def processor(variant, full, table, settings, kind, projected_pixels=None, *, local_scale=None):
    def process(raw):
        frame = variant.transform(raw)
        # Keep the canonical presentation/replay image in the timing budget.
        if variant is not full:
            full.transform(raw)
        balls = find_balls(frame, settings, table, local_scale=local_scale)
        kwargs = {}
        if projected_pixels is not None:
            kwargs["measure"] = partial(original_colour, raw, projected_pixels, full.camera_pixels)
        layout, _ = ball_layout(
            frame, balls, table.size[0], kind, individual_diameters=local_scale is not None, **kwargs
        )
        return balls, [ball["ball"] for ball in layout]

    return process


def read_image(path: Path) -> Frame:
    flags = cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION
    frame = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), flags)
    if frame is None:
        raise ValueError(f"cannot decode {path}")
    return frame


def read_dataset(path: Path, kind: GameKind):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    empty = [read_image(path.parent / name) for name in data["empty"]]
    if not empty or not data["frames"]:
        raise ValueError("provide at least one empty image and one scored image")
    h, w = empty[0].shape[:2]
    if any(f.shape != empty[0].shape for f in empty):
        raise ValueError("all original camera images must have identical dimensions")
    names = {ball.name for ball in kind.balls}

    def samples():
        for row in data["frames"]:
            name = row["image"]
            frame = read_image(path.parent / name)
            if frame.shape != empty[0].shape:
                raise ValueError(f"{name} has different dimensions from the empty calibration images")
            balls = [tuple(ball) for ball in row["balls"]]
            for x, y, label in balls:
                if not (0 <= x < w and 0 <= y < h and (label is None or label in names)):
                    raise ValueError(f"invalid position or label in {name}: {(x, y, label)}")
            yield Sample(name, frame, balls)

    return empty, samples()


def real_fixtures():
    empty = read_image(FIXTURES / "empty-table.png")
    occupied = read_image(FIXTURES / "balls-by-the-cushions.png")
    balls = [
        (209, 38, "8"),
        (45, 45, None),
        (447, 51, None),
        (46, 82, "cue"),
        (380, 88, None),
        (283, 155, None),
        (450, 173, None),
        (204, 177, None),
        (47, 192, None),
        (449, 231, None),
        (118, 239, None),
        (49, 242, None),
    ]
    return empty, Sample("real-cushions", occupied, balls)


def proxy_fixtures(empty, cushion, full, projected, kind):
    """Generate an identical proxy camera input for each variant from the straightened cloth fixture."""
    width, height = full.camera_pixels.shape[1::-1]
    h, w = empty.shape[:2]
    x, y = np.moveaxis(projected, -1, 0)
    map_x = (x + 0.5) * w / width - 0.5
    map_y = (y + 0.5) * h / height - 0.5

    def camera(frame):
        return cv2.remap(frame, map_x, map_y, cv2.INTER_LINEAR)

    drawn = empty.copy()
    labels = [(62, 53, "cue"), (420, 72, "3"), (243, 145, "9"), (438, 199, "4"), (100, 222, "8")]
    colours = {ball.name: ball.colour for ball in kind.balls}
    for bx, by, label in labels:
        bgr = tuple(bytes.fromhex(colours[label][1:])[::-1])
        cv2.circle(drawn, (bx, by), 5, (223, 231, 234) if label in ("cue", "9") else bgr, -1)
        if label == "9":
            cv2.rectangle(drawn, (bx - 4, by - 1), (bx + 4, by + 1), bgr, -1)

    relit = np.clip(drawn.astype(np.float32) * np.linspace(0.82, 1.26, w)[None, :, None], 0, 255)
    relit = relit.astype(np.uint8)
    cv2.ellipse(relit, (449, 52), (5, 3), 36, 0, 360, (173, 205, 230), -1)

    def sample(name, frame, balls):
        points = full.to_camera(np.array([ball[:2] for ball in balls]).reshape(-1, 2))
        return Sample(
            name,
            camera(frame),
            [(float(x), float(y), ball[2]) for (x, y), ball in zip(points, balls, strict=True)],
        )

    return [camera(empty)], [
        sample("proxy-empty", empty, []),
        sample("proxy-real-cushions", cushion.frame, cushion.balls),
        sample("proxy-known-labels", drawn, labels),
        sample("proxy-relit-with-glare", relit, labels),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, nargs="?", help="JSON manifest of original camera images")
    parser.add_argument("--crop", type=crop_arg, default=TABLE_CROP)
    parser.add_argument("--rotate", choices=(0, 90, 180, 270), type=int, default=0)
    parser.add_argument("--lens-focal", type=float, default=LENS_FOCAL)
    parser.add_argument("--lens-centre", type=point_arg, default=LENS_CENTRE)
    parser.add_argument("--tilt", type=float, default=0)
    parser.add_argument("--kind", choices=GAME_KINDS, default="8-ball")
    parser.add_argument("--repeats", type=int, default=30)
    parser.add_argument("--match-radius", type=float, default=13, help="match tolerance in original pixels")
    parser.add_argument("--json", type=Path, help="save scores and timings for each frame")
    args = parser.parse_args()
    if args.repeats < 1 or not np.isfinite(args.match_radius) or args.match_radius <= 0:
        parser.error("repeats and match radius must be positive")
    if not np.all(np.isfinite([args.lens_focal, *args.lens_centre, args.tilt])) or args.lens_focal <= 0:
        parser.error("lens settings must be finite and focal length must be positive")
    if args.manifest is None and (
        args.crop,
        args.rotate,
        args.lens_focal,
        args.lens_centre,
        args.tilt,
        args.kind,
    ) != (TABLE_CROP, 0, LENS_FOCAL, LENS_CENTRE, 0, "8-ball"):
        parser.error("use the default camera and game settings with the bundled fixtures")

    settings, kind = ShotSettings(), GAME_KINDS[args.kind]
    cv2.setNumThreads(1)
    try:
        if args.manifest is None:
            size = (1920, 1080)
            real_empty, real_sample = real_fixtures()
        else:
            empty, samples = read_dataset(args.manifest, kind)
            size = empty[0].shape[1::-1]
        x, y, w, h = args.crop
        if x + w > size[0] or y + h > size[1]:
            raise ValueError("crop extends outside the original camera image")

        full = geometry(size, args, settings, 1.0)
        project = partial(project_full, size, args, full)
        xs, ys = np.meshgrid(np.arange(size[0], dtype=np.float32), np.arange(size[1], dtype=np.float32))
        projected = np.dstack(project(xs, ys)).astype(np.float32)
        if args.manifest is None:
            empty, samples = proxy_fixtures(real_empty, real_sample, full, projected, kind)
        full_table = learn_full(empty, settings, full.transform)
        variants = [("full", processor(full, full, full_table, settings, kind), full.to_camera)]
        for name, strength in (("partial", 0.7), ("raw", None)):
            variant = geometry(size, args, settings, strength)
            points = detection_projection(full_table, variant, full, project)
            table = curved_calibration(empty, settings, full_table, variant, points)
            variants.append((name, processor(variant, full, table, settings, kind), variant.to_camera))
            if strength is None:
                local_scale = local_ball_scale(points, full_table.box[2], table.box[2])
                tuned = replace(settings, aspect=RAW_ASPECT)
                process = processor(variant, full, table, tuned, kind, local_scale=local_scale)
                variants.append(("raw-tuned", process, variant.to_camera))
        variants.append(
            (
                "full-original-colour",
                processor(full, full, full_table, settings, kind, projected),
                full.to_camera,
            )
        )
        results = evaluate(samples, args.repeats, args.match_radius, variants)
        if args.manifest is None:
            pixels = np.empty((0, 0, 2), np.float32)
            straight = Geometry(make_transform(), pixels, pixels)
            area = learn_full([real_empty], settings)
            baseline = processor(straight, straight, area, settings, kind)
            results.update(
                evaluate([real_sample], args.repeats, 2.5, [("real-straightened", baseline, np.asarray)])
            )
        if args.json:
            options = vars(args).copy()
            options.pop("json")
            options["manifest"] = str(args.manifest.resolve()) if args.manifest else None
            report = {
                "opencv": cv2.__version__,
                "opencv_threads": 1,
                "size": size,
                "options": options,
                "variants": results,
            }
            args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))

    source = (
        "inverse-projected fixtures and separate real baseline"
        if args.manifest is None
        else str(args.manifest)
    )
    count = len(results["full"]["frames"])
    print(f"{source} | {count} comparison frames | {size[0]}x{size[1]} | OpenCV {cv2.__version__}")
    print(f"{'variant':<23} {'missed':>6} {'phantom':>7} {'wrong/labeled':>13} {'p50 ms':>8} {'p95 ms':>8}")
    for name, row in results.items():
        s = row["summary"]
        labels = f"{s['wrong_labels']}/{s['label_matches']}"
        print(
            f"{name:<23} {s['missed']:>6} {s['phantom']:>7} {labels:>13}"
            f" {s['p50_ms']:>8.3f} {s['p95_ms']:>8.3f}"
        )


if __name__ == "__main__":
    main()
