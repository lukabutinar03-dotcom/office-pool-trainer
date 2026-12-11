"""Lists the shots the detector finds in a video file, to tune the shot options on clips filmed at the table.

Reads the clip as fast as it can (not in real time) with the same options as `web.py`, and prints each shot
and how many balls it found. With `--moves` it also lists every second in which a ball moved. Example:

    python replay/find_shots.py table-clip.mp4 --crop 460,290,1040,740 --shot-move 0.2

Then pass the options that work to `web.py`.

Balls are found as what differs from the empty table's picture (table_area.py), so the clip needs one: by
default it is learnt from the clip's own first 10 seconds, which then must show the empty table. Or give a
clip of the empty table with `--empty`, or the table the app learnt with `--table` (its `table.json`, the
empty table's picture next to it), for a clip recorded from the app's own stream (`/stream/table/live`,
already cropped and straightened, so without `--crop` or `--straighten`).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

import cv2
import numpy as np
from frames import make_transform
from options import add_shot_options, check_shot_options, crop_arg, shot_settings
from shot_benchmark import benchmark_report, load_marks, score_shots
from shot_replay import ClipSettings, clip_for
from shots import Shot, ShotDetector, ShotSettings, shrink
from table_area import TableLock


def benchmark_inputs(args: argparse.Namespace) -> list[Path]:
    """Include the empty-table image named by the saved calibration."""
    inputs = [Path(path) for path in (args.clip, args.annotations, args.empty, args.table) if path]
    if args.table:
        table = Path(args.table)
        try:
            data = json.loads(table.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("empty"), str):
                inputs.append(table.with_name(data["empty"]))
        except (OSError, ValueError):
            pass  # The calibration loader reports malformed or unreadable inputs.
    return inputs


def report_overwrites_input(output: Path, inputs: list[Path]) -> bool:
    """Check both path aliases and hard links to the same file."""
    output = output.resolve()
    for source in inputs:
        if source.resolve() == output:
            return True
        try:
            if source.samefile(output):
                return True
        except FileNotFoundError:
            continue
    return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("clip", help="video file filmed by the table camera")
    p.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help="turn the table image")
    p.add_argument("--crop", type=crop_arg, help="cut the table image to x,y,w,h (camera pixels)")
    p.add_argument("--moves", action="store_true", help="also list every second in which a ball moved")
    p.add_argument("--annotations", type=Path, help="score against hand-marked shot intervals in a JSON file")
    p.add_argument("--json", type=Path, help="write the benchmark results to a JSON file")
    empty = p.add_mutually_exclusive_group()
    empty.add_argument(
        "--empty", help="a clip of the empty table, filmed like the clip, to learn the table from"
    )
    empty.add_argument("--table", help="the table the app learnt: its table.json (from the --data folder)")
    add_shot_options(p)
    args = p.parse_args(argv)
    check_shot_options(p, args)
    if args.json:
        if not args.annotations:
            p.error("--json requires --annotations")
        try:
            if report_overwrites_input(args.json, benchmark_inputs(args)):
                p.error("--json must differ from the benchmark inputs")
        except (OSError, RuntimeError) as e:
            p.error(f"cannot check benchmark output path: {e}")
    return args


def find_shots(
    frames, fps: float, settings: ShotSettings, table: TableLock | None = None
) -> tuple[list[tuple[float, Shot]], list[tuple[int, int]]]:
    """Run the detector over `frames` at `fps`: (time found, shot) for every shot, and for every frame the
    number of balls found and of balls that moved. `table` is the table locked in place, if not learnt from
    the first frames."""
    detector = ShotDetector(settings, table)
    reference = table.area if table is not None else None
    shots, counts = [], []
    for i, frame in enumerate(frames):
        if reference is not None:
            frame = shrink(frame, settings.width)
            if not reference.fits(frame):
                height, width = frame.shape[:2]
                expected_width, expected_height = reference.size
                raise OSError(
                    f"clip frame is {width}x{height} at detection size, but the supplied calibration is "
                    f"{expected_width}x{expected_height}; check the crop, rotation and --shot-width"
                )
        t = i / fps
        shot = detector.update(t, frame)
        counts.append((detector.balls, detector.moving_balls))
        if shot is not None:
            shots.append((t, shot))
    return shots, counts


def learn_table(frames, fps: float, settings: ShotSettings) -> TableLock | None:
    """The table learnt from `frames` of the empty table at `fps`; None if they are too few or show none."""
    lock = TableLock(settings)
    for i, frame in enumerate(frames):
        if lock.update(i / fps, shrink(frame, settings.width)) is not None:
            return lock
    return None


def clip_fps(path: str) -> float:
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    return fps if 1 <= fps <= 240 else 30.0


def read_frames(path: str, transform):
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise OSError(f"cannot open video file {path!r}")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                return
            yield transform(frame)
    finally:
        cap.release()


def report(
    shots: list[tuple[float, Shot]],
    counts: list[tuple[int, int]],
    clip: ClipSettings,
    fps: float = 30.0,
    moves: bool = False,
) -> str:
    lines = []
    for n, (reported, shot) in enumerate(shots, start=1):
        c = clip_for(shot, n, clip)
        lines.append(
            f"shot {n}: balls moved {shot.start:.1f}-{shot.end:.1f} s ({shot.duration:.1f} s), found at "
            f"{reported:.1f} s, replay {c.start:.1f}-{c.end:.1f} s"
        )
    if not shots:
        lines.append("no shots found")
    if moves:
        # One line per second in which a ball moved: the most balls moving at once, and how many frames.
        per_second: dict[int, list[int]] = {}
        for i, (_, moving) in enumerate(counts):
            if moving:
                per_second.setdefault(int(i / fps), []).append(moving)
        for second, moving in sorted(per_second.items()):
            lines.append(f"  {second} s: up to {max(moving)} balls moving, in {len(moving)} frames")
    if counts:
        found = [balls for balls, _ in counts]
        lines.append(
            f"balls found per frame: median {int(np.median(found))}, fewest {min(found)}, most {max(found)}"
        )
    return "\n".join(lines)


def main() -> None:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    fps = clip_fps(args.clip)
    settings, clip = shot_settings(args)
    transform = make_transform(args.rotate, args.crop)
    table = None
    try:
        marks = load_marks(args.annotations) if args.annotations else None
        if args.table:
            table = TableLock.from_file(settings, Path(args.table))
            if table.area is None:
                sys.exit(f"cannot read the table from {args.table} (see the log above)")
        elif args.empty:
            table = learn_table(read_frames(args.empty, transform), clip_fps(args.empty), settings)
            if table is None:
                sys.exit(f"no table found in {args.empty}: it needs 10 s of the empty table")
        shots, counts = find_shots(read_frames(args.clip, transform), fps, settings, table)
        if marks is not None:
            if not counts:
                raise ValueError("the clip has no readable frames")
            duration = len(counts) / fps
            if marks and marks[-1][0].end > duration:
                raise ValueError(f"the last marked shot ends after the decoded clip ({duration:.3f} s)")
            result = score_shots(marks, shots)
            if args.json:
                result.update(fps=fps, duration=duration, shot_settings=asdict(settings))
                args.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as e:
        sys.exit(str(e))
    print(report(shots, counts, clip, fps, args.moves))
    if marks is not None:
        print(benchmark_report(result))


if __name__ == "__main__":
    main()
