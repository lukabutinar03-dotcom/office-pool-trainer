"""Command-line options: the cameras (shared by the OpenCV window `replay.py` and the web screen `web.py`) and
shot detection (web screen only)."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

from feed import Feed
from frames import LENS_CENTRE, LENS_FOCAL, Frame, Transform, make_transform, parse_crop
from shot_replay import ClipSettings
from shots import ShotSettings, shrink
from sources import TEST_PATTERN, CameraControls, source_opener

FrameWatcher = Callable[[float, Frame], None]


def point_arg(text: str) -> tuple[float, float]:
    try:
        x, y = (float(p) for p in text.split(","))
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"expected x,y in pixels, got {text!r}") from e
    return x, y


def crop_arg(text: str) -> tuple[int, int, int, int]:
    try:
        return parse_crop(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def add_camera_options(p: argparse.ArgumentParser) -> None:
    """Add the options for the cameras, the delay and the replay buffer."""
    p.add_argument(
        "--camera",
        default="0",
        help=f"table camera: device index, stream URL, video file, or '{TEST_PATTERN}'",
    )
    p.add_argument("--stroke", help="optional stroke camera (phone): device index, stream URL or video file")
    p.add_argument("--delay", type=float, default=10.0, help="replay delay in seconds (default 10)")
    # 1080p at 30 fps: the table camera's only mode that shows the whole 180 degree view. Its 720p 60 fps
    # mode crops the sensor, and 720p at 30 fps falls back to 9 fps.
    p.add_argument("--width", type=int, default=1920, help="camera width to ask for (default 1920)")
    p.add_argument("--height", type=int, default=1080, help="camera height to ask for (default 1080)")
    p.add_argument("--fps", type=int, default=30, help="camera frame rate to ask for (default 30)")
    p.add_argument(
        "--table-output-width",
        type=int,
        metavar="PIXELS",
        help="maximum table image width after crop and rotation, for live view and replays;"
        " leave unset to keep full detail",
    )
    # Fixed picture settings for the table camera. Its automatic exposure and white balance shift the colours
    # with the light and with what is on the table, which moves the cloth and the balls' colours (#129).
    p.add_argument(
        "--exposure",
        type=float,
        help="table camera: fixed exposure, in the camera's unit (on Windows log2 of seconds, so -6 is"
        " 1/64 s); left out = automatic",
    )
    p.add_argument(
        "--white-balance",
        type=int,
        metavar="KELVIN",
        help="table camera: fixed white balance as a colour temperature, for example 4000;"
        " left out = automatic",
    )
    p.add_argument(
        "--gain", type=float, help="table camera: fixed gain, in the camera's unit; left out = automatic"
    )
    p.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help="turn the table image")
    p.add_argument("--crop", type=crop_arg, help="cut the table image to x,y,w,h (camera pixels)")
    p.add_argument(
        "--straighten",
        type=float,
        nargs="?",
        const=1.0,
        metavar="STRENGTH",
        help="take the fisheye curve out of the table image: 1 (the default) makes the cushions straight,"
        " less keeps some of the curve (0.5 keeps balls round at the edges)",
    )
    p.add_argument(
        "--lens-focal",
        type=float,
        default=LENS_FOCAL,
        help=f"table lens, for --straighten: pixels per radian at 1920 wide (default {LENS_FOCAL:g})",
    )
    p.add_argument(
        "--lens-centre",
        type=point_arg,
        default=LENS_CENTRE,
        metavar="X,Y",
        help="table lens, for --straighten: where its centre is in the 1920x1080 image"
        f" (default {LENS_CENTRE[0]:g},{LENS_CENTRE[1]:g})",
    )
    p.add_argument(
        "--tilt",
        type=float,
        default=0.0,
        metavar="DEGREES",
        help="with --straighten: turn the view for a camera hanging tilted; more widens the top of the"
        " table, less (negative) the bottom (default 0)",
    )
    p.add_argument(
        "--stroke-rotate", type=int, default=0, choices=[0, 90, 180, 270], help="turn the stroke image"
    )
    p.add_argument(
        "--jpeg-quality",
        type=int,
        default=85,
        help="compress buffered frames (1-100) to save memory; 0 = off",
    )


def check_camera_options(p: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject values argparse cannot check by itself (exits with a usage message)."""
    if args.delay <= 0:
        p.error("--delay must be more than 0")
    if not 0 <= args.jpeg_quality <= 100:
        p.error("--jpeg-quality must be 0 to 100")
    if args.table_output_width is not None and args.table_output_width < 1:
        p.error("--table-output-width must be more than 0")
    if args.straighten is not None and not 0 < args.straighten <= 1:
        p.error("--straighten must be more than 0 and at most 1")
    if args.lens_focal <= 0:
        p.error("--lens-focal must be more than 0")
    if not -30 <= args.tilt <= 30:
        p.error("--tilt must be -30 to 30 degrees")
    if args.white_balance is not None and not 1000 <= args.white_balance <= 15000:
        p.error("--white-balance must be 1000 to 15000 kelvin")
    if args.gain is not None and args.gain < 0:
        p.error("--gain must be 0 or more")


# (option, ShotSettings field, type, help). The default comes from ShotSettings.
SHOT_OPTIONS = [
    ("--shot-still", "still", float, "seconds without a ball moving that end a shot"),
    ("--shot-shortest", "shortest", float, "shorter ball movement is not a shot (a nudge), in seconds"),
    ("--shot-longest", "longest", float, "longer ball movement is not a shot (racking), in seconds"),
    ("--shot-move", "move", float, "how far a ball must move to count, in ball widths"),
    ("--shot-gap", "gap", float, "seconds back to the older picture balls are also compared with"),
    (
        "--shot-jitter",
        "jitter",
        float,
        "seconds before --shot-gap of spots a ball must have left to count as moving (0: off)",
    ),
    ("--shot-width", "width", int, "width in pixels of the small picture the balls are found on"),
    ("--cloth-hue", "cloth_hue", int, "how far a hue (0-179) may be from the cloth's to count as cloth"),
    (
        "--cloth-shadow",
        "cloth_shadow",
        float,
        "how dark cloth in a shadow may get, as a share of its brightness",
    ),
    ("--ball-min", "ball_min", float, "the smallest ball's width, as a share of the cloth's width"),
    ("--ball-max", "ball_max", float, "the largest ball's width, as a share of the cloth's width"),
    (
        "--ball-contrast",
        "contrast",
        float,
        "how far a ball's colour must be from the cloth around it (CIELAB distance, 0-255 scale)",
    ),
    (
        "--ball-surround",
        "surround",
        float,
        "how far around a spot the cloth's colour is taken from, as a share of the picture's width",
    ),
    (
        "--ball-aspect",
        "aspect",
        float,
        "how many times wider than tall (or taller than wide) a ball may look",
    ),
    (
        "--ball-edge",
        "edge",
        float,
        "how far a ball's centre must be from the cloth's edge, as a share of its width, until the table is"
        " learnt",
    ),
    (
        "--ball-differ",
        "differ",
        float,
        "on the table learnt, how far a ball's colour must be from the empty table's at the same spot"
        " (CIELAB distance, 0-255 scale)",
    ),
]


def add_shot_options(p: argparse.ArgumentParser) -> None:
    """Add the options for shot detection and the shot replay (defaults: ShotSettings, ClipSettings)."""
    shot, clip = ShotSettings(), ClipSettings()
    g = p.add_argument_group(
        "shot detection",
        "how balls are found, when they count as moving, and which part of a shot is replayed",
    )
    for option, field, kind, text in SHOT_OPTIONS:
        default = getattr(shot, field)
        g.add_argument(option, type=kind, default=default, help=f"{text} (default {default:g})")
    g.add_argument(
        "--replay-before",
        type=float,
        default=clip.before,
        help=f"seconds replayed before the first ball moved (default {clip.before:g})",
    )
    g.add_argument(
        "--replay-after",
        type=float,
        default=clip.after,
        help=f"seconds replayed after the last ball stopped (default {clip.after:g})",
    )
    g.add_argument(
        "--replay-longest",
        type=float,
        default=clip.longest,
        help=f"the longest replay in seconds; longer shots are cut off at the end (default {clip.longest:g})",
    )
    g.add_argument(
        "--history",
        type=float,
        default=20.0,
        help="seconds of every camera kept in memory to replay shots from (default 20)",
    )


def check_shot_options(p: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Reject shot options that cannot work (exits with a usage message)."""
    if args.shot_width < 64:
        p.error("--shot-width must be at least 64")
    if not 0 <= args.cloth_hue <= 90:
        p.error("--cloth-hue must be 0 to 90")
    if not 0 <= args.ball_edge < 0.5:
        p.error("--ball-edge must be 0 to 0.5")
    if args.ball_differ <= 0:
        p.error("--ball-differ must be more than 0")
    if args.ball_aspect < 1:
        p.error("--ball-aspect must be at least 1")
    if args.ball_contrast <= 0:
        p.error("--ball-contrast must be more than 0")
    if not 0 < args.ball_surround <= 0.5:
        p.error("--ball-surround must be more than 0 and at most 0.5")
    if not 0 <= args.cloth_shadow <= 1:
        p.error("--cloth-shadow must be 0 to 1")
    if not 0 < args.ball_min < args.ball_max <= 1:
        p.error("--ball-min and --ball-max must be more than 0, at most 1, and --ball-min the smaller")
    for name in ("shot_still", "shot_gap", "shot_move", "replay_longest"):
        if getattr(args, name) <= 0:
            p.error(f"--{name.replace('_', '-')} must be more than 0")
    for name in ("shot_shortest", "shot_jitter", "replay_before", "replay_after"):
        if getattr(args, name) < 0:
            p.error(f"--{name.replace('_', '-')} must not be negative")
    if args.shot_longest < args.shot_shortest:
        p.error("--shot-longest must not be less than --shot-shortest")
    # A clip starts playing once the balls have been still for --shot-still, and its first frame must still be
    # in memory then (and a little later, for Replay last shot).
    needed = args.replay_longest + args.shot_still
    if args.history < needed:
        p.error(f"--history must be at least --replay-longest + --shot-still ({needed:g} s)")


def shot_settings(args: argparse.Namespace) -> tuple[ShotSettings, ClipSettings]:
    values = {field: getattr(args, option[2:].replace("-", "_")) for option, field, _, _ in SHOT_OPTIONS}
    clip = ClipSettings(before=args.replay_before, after=args.replay_after, longest=args.replay_longest)
    return ShotSettings(**values), clip


def table_camera_key(args: argparse.Namespace) -> str:
    """The options that shape the table picture, as text. The table locked in place (table_area.py) is learnt
    again when this changes."""
    source = args.camera
    if source.isdigit():
        source = str(int(source))
    elif source != TEST_PATTERN and "://" not in source:
        source = str(Path(source).resolve())
    fingerprint = sha256(source.encode()).hexdigest()
    key = (
        f"source={fingerprint} size={args.width}x{args.height} rotate={args.rotate} "
        f"crop={args.crop} straighten={args.straighten} "
        f"lens={args.lens_focal:g}@{args.lens_centre[0]:g},{args.lens_centre[1]:g} tilt={args.tilt:g} "
        f"shot-width={args.shot_width}"
    )
    return key if args.table_output_width is None else f"{key} output-width={args.table_output_width}"


def make_feed(
    name: str,
    spec: str,
    args: argparse.Namespace,
    transform: Transform,
    history: float = 0.0,
    on_frame: FrameWatcher | None = None,
    controls: CameraControls | None = None,
    *,
    on_latest_frame: FrameWatcher | None = None,
) -> Feed:
    return Feed(
        name,
        source_opener(spec, args.width, args.height, args.fps, controls),
        args.delay,
        transform,
        args.jpeg_quality,
        history=history,
        on_frame=on_frame,
        on_latest_frame=on_latest_frame,
    )


def make_feeds(
    args: argparse.Namespace,
    history: float = 0.0,
    on_table_frame: FrameWatcher | None = None,
    *,
    on_latest_table_frame: FrameWatcher | None = None,
) -> tuple[Feed, Feed | None]:
    """The table feed and, if `--stroke` was given, the stroke feed. Not started yet.

    Both keep `history` seconds of frames for shot replays. `on_table_frame` sees every table frame,
    and `on_latest_table_frame` samples the newest buffered table frame on a worker thread.
    """
    camera_view = make_transform(
        args.rotate, args.crop, args.straighten, args.lens_focal, args.tilt, args.lens_centre
    )
    output_width = args.table_output_width

    def table_transform(frame: Frame) -> Frame:
        frame = camera_view(frame)
        if output_width is not None and frame.size:
            frame = shrink(frame, output_width)
        return frame

    controls = CameraControls(args.exposure, args.white_balance, args.gain)
    table = make_feed(
        "table", args.camera, args, table_transform, history, on_table_frame, controls,
        on_latest_frame=on_latest_table_frame,
    )  # fmt: skip
    stroke = None
    if args.stroke:
        stroke = make_feed("stroke", args.stroke, args, make_transform(args.stroke_rotate), history=history)
    return table, stroke
