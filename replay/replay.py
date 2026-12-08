"""Stage 1: instant replay. Shows the table camera (and optionally a stroke camera) a few seconds late.

This is the OpenCV window version; `web.py` shows the same picture in a browser and is replacing it.
Run `python replay/replay.py --help` for the options. Without any camera, try `--camera test` (a generated
test pattern) or `--camera some-clip.mp4` (played in real time and looped).
"""

from __future__ import annotations

import os

# Windows: without this, opening a USB camera through Media Foundation takes about 14 s instead of 1 s
# (measured with the table camera), at every start and every reconnect. OpenCV reads it when it loads,
# so it has to be set before anything imports cv2.
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
# Native video backends can log the stream address before Python handles an error.
os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"

import argparse  # noqa: E402
import logging  # noqa: E402
import time  # noqa: E402

import cv2  # noqa: E402
from options import add_camera_options, check_camera_options, make_feeds  # noqa: E402
from screen import compose, screen_panels  # noqa: E402

WINDOW = "pool"
KEYS = "q/Esc quit   d replay   l live   i live inset on/off   f full screen on/off"


def parse_size(text: str) -> tuple[int, int]:
    """Parse `1920x1080` into (width, height)."""
    w, sep, h = text.lower().partition("x")
    if not sep or not w.isdigit() or not h.isdigit() or int(w) == 0 or int(h) == 0:
        raise argparse.ArgumentTypeError(f"expected WIDTHxHEIGHT like 1920x1080, got {text!r}")
    return int(w), int(h)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=f"Keys: {KEYS}")
    add_camera_options(p)
    p.add_argument("--screen", type=parse_size, default=(1920, 1080), help="screen size (default 1920x1080)")
    p.add_argument("--fullscreen", action="store_true", help="start in full screen")
    args = p.parse_args(argv)
    check_camera_options(p, args)
    return args


def set_fullscreen(on: bool) -> None:
    cv2.setWindowProperty(WINDOW, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN if on else cv2.WINDOW_NORMAL)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    table, stroke = make_feeds(args)
    feeds = [f for f in (table, stroke) if f is not None]
    for f in feeds:
        f.start()

    width, height = args.screen
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WINDOW, width // 2, height // 2)
    fullscreen = args.fullscreen
    set_fullscreen(fullscreen)
    replay, show_inset = True, True
    frame_seconds = 1.0 / max(1, args.fps)
    logging.info("Keys: %s", KEYS)
    try:
        while True:
            started = time.monotonic()
            main_panel, side, inset = screen_panels(table, stroke, replay, show_inset, started)
            cv2.imshow(WINDOW, compose(width, height, main_panel, side, inset))
            wait_ms = max(1, int((frame_seconds - (time.monotonic() - started)) * 1000))
            key = cv2.waitKey(wait_ms) & 0xFF
            if key in (ord("q"), 27) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == ord("d"):
                replay = True
            elif key == ord("l"):
                replay = False
            elif key == ord("i"):
                show_inset = not show_inset
            elif key == ord("f"):
                fullscreen = not fullscreen
                set_fullscreen(fullscreen)
    finally:
        for f in feeds:
            f.stop()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
