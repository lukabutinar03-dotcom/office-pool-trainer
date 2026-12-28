"""Web screen: the table as a web page that replays every shot, for a full-screen browser (Edge kiosk mode).

Shows the table live, with the stroke camera on the right if there is one. When a shot ends (the balls
moved, then the table was still again), it plays the shot back once at normal speed, then returns to live.
Phones are the remote: they open http://<this PC>:8000/ from the QR code on the screen to start games.
The fixed delay of `replay.py`, which it is replacing, is a key away. Open http://localhost:8000/screen once
it runs. Without any camera, try `--camera test`: its ball is hit every 11 s. Run
`python replay/web.py --help` for the options.
"""

from __future__ import annotations

import os

# Windows: without this, opening a USB camera through Media Foundation takes about 14 s instead of 1 s.
# OpenCV reads it when it loads, so it has to be set before anything imports cv2 (see replay.py).
os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
# Native video backends can log the stream address before Python handles an error.
os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"

import argparse  # noqa: E402
import logging  # noqa: E402
import socket  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
from collections.abc import Callable  # noqa: E402
from logging.handlers import RotatingFileHandler  # noqa: E402
from pathlib import Path  # noqa: E402

import uvicorn  # noqa: E402
from frames import Frame  # noqa: E402
from game_kinds import KINDS  # noqa: E402
from game_recording import GameRecorder  # noqa: E402
from games import Table  # noqa: E402
from options import (  # noqa: E402
    add_camera_options,
    add_shot_options,
    check_camera_options,
    check_shot_options,
    make_feeds,
    shot_settings,
    table_camera_key,
)
from replay_archive import ARCHIVE_NAME, ReplayArchive  # noqa: E402
from score_backups import ScoreBackups  # noqa: E402
from shot_replay import ShotReplay  # noqa: E402
from shots import ShotDetector  # noqa: E402
from store import DB_NAME, Store  # noqa: E402
from table_area import TableLock  # noqa: E402
from webapp import create_app  # noqa: E402

log = logging.getLogger("web")

# Next to the repo for development (git ignores it). The table PC passes a folder a deploy never replaces.
DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data"
ANY_HOST = "0.0.0.0"  # noqa: S104
TABLE_FILE = "table.json"  # in --data: where the table is in the picture, locked in place (table_area.py)

KEYS = (
    "a shot replays   d fixed delay   l live   v virtual table   r replay last shot   "
    "space skip replay   i live inset in fixed delay   f full screen on/off (keys work on the page)"
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=f"Keys: {KEYS}")
    add_camera_options(p)
    p.add_argument(
        "--host",
        default="127.0.0.1",
        help="address to listen on: 127.0.0.1 (default) is this PC only, 0.0.0.0 the whole network",
    )
    p.add_argument("--port", type=int, default=8000, help="port to listen on (default 8000)")
    p.add_argument("--log-file", help="log to this file (kept to about 4 MB) instead of the console")
    p.add_argument(
        "--data",
        default=str(DEFAULT_DATA),
        help="folder for players, games and saved replays (default: data next to the app; the table PC "
        "keeps it outside the folder a deploy replaces)",
    )
    p.add_argument(
        "--sounds",
        help="folder of sound files of your own, such as foul.mp3, played instead of the screen's own sounds "
        "(default: sounds in the --data folder)",
    )
    p.add_argument(
        "--remote-url",
        help="address phones open for the remote, shown as a QR code (default: this PC's address on the "
        "network, found by itself)",
    )
    p.add_argument(
        "--game",
        choices=KINDS,
        default=KINDS[0],
        help=f"the kind of game before the first one is played, for the virtual table (default {KINDS[0]}); "
        "after that, the game being played or set up, or the last one",
    )
    add_shot_options(p)
    p.add_argument(
        "--background-detection",
        action="store_true",
        help="detect shots on a separate thread, sampling the newest frame when detection falls behind",
    )
    p.add_argument(
        "--no-trails",
        action="store_true",
        help="don't draw the balls' trails on shot replays (they cost the table PC some work during one)",
    )
    args = p.parse_args(argv)
    check_camera_options(p, args)
    check_shot_options(p, args)
    if args.table_output_width is not None and args.table_output_width < args.shot_width:
        p.error(f"--table-output-width must be at least --shot-width ({args.shot_width} pixels)")
    if not 1 <= args.port <= 65535:
        p.error("--port must be 1 to 65535")
    if args.sounds is None:
        args.sounds = str(Path(args.data) / "sounds")
    return args


def network_address() -> str | None:
    """This PC's address on the local network, or None. Asks which way a packet would leave; sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            address = s.getsockname()[0]
        except OSError:
            return None
    return None if address.startswith("127.") else address


def remote_url(
    host: str, port: int, given: str | None = None, find: Callable[[], str | None] = network_address
) -> str:
    """Where phones open the remote. Only this PC can open it when the app listens on 127.0.0.1."""
    if given:
        return given
    if host == ANY_HOST:
        host = find() or "localhost"
    elif host in ("127.0.0.1", "::1"):
        host = "localhost"
    return f"http://{host}:{port}/"


def setup_logging(log_file: str | None) -> None:
    handlers = None
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers = [RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    if log_file:

        def log_uncaught(exc_type, exc_value, traceback):
            log.critical("Uncaught exception", exc_info=(exc_type, exc_value, traceback))

        def log_thread_exception(args):
            if args.exc_type is not SystemExit:
                log.critical(
                    "Uncaught exception in %s",
                    args.thread.name,
                    exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
                )

        sys.excepthook = log_uncaught
        threading.excepthook = log_thread_exception
    # Under pythonw (no console, as on the table PC) there is no stdout or stderr; give libraries somewhere
    # harmless to write.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w"))  # noqa: SIM115


def main() -> None:
    args = parse_args()
    setup_logging(args.log_file)
    shot, clip = shot_settings(args)
    locked = TableLock(shot, Path(args.data) / TABLE_FILE, table_camera_key(args))
    shots = ShotReplay(
        ShotDetector(shot, locked), clip, history=args.history, trails=not args.no_trails,
        background_detection=args.background_detection,
    )  # fmt: skip
    recorder = GameRecorder(Path(args.data) / "game-recordings")

    def on_table_frame(timestamp: float, frame: Frame) -> None:
        recorder.add_frame(timestamp, frame)
        if not args.background_detection:
            shots.on_frame(timestamp, frame)

    table, stroke = make_feeds(
        args,
        history=args.history,
        on_table_frame=on_table_frame,
        on_latest_table_frame=shots.on_frame if args.background_detection else None,
    )
    store = Store(Path(args.data) / DB_NAME)
    backups = ScoreBackups(store.path)
    games = Table(store, shots, default_kind=args.game)
    remote = remote_url(args.host, args.port, args.remote_url)
    quality = args.jpeg_quality or 85
    archive = ReplayArchive(
        Path(args.data) / ARCHIVE_NAME, (table, stroke) if stroke is not None else (table,),
        trails=shots.trails, jpeg_quality=quality,
    )  # fmt: skip
    app = create_app(
        table, stroke, fps=args.fps, jpeg_quality=quality, shots=shots, games=games,
        remote_url=remote, sounds=Path(args.sounds), archive=archive, recorder=recorder,
    )  # fmt: skip
    shown_host = "localhost" if args.host in ("127.0.0.1", ANY_HOST) else args.host
    log.info("Screen at http://%s:%d/screen   Keys: %s", shown_host, args.port, KEYS)
    log.info("Remote at %s   Database %s", remote, store.path)
    log.info("Saved shot replays at %s", archive.path)
    log.info("Sound files of your own go in %s (see replay/sounds.py)", args.sounds)
    if args.host not in (ANY_HOST, "::") and not args.remote_url:
        log.info("Phones can't reach the remote while the app listens on %s; add --host 0.0.0.0", args.host)
    # log_config=None: uvicorn logs through our handlers (console or file). Streams never end by themselves,
    # so don't wait long for them when stopping.
    try:
        backups.start()
        uvicorn.run(
            app,
            host=args.host,
            port=args.port,
            log_config=None,
            log_level="warning",
            access_log=False,
            timeout_graceful_shutdown=2,
        )
    finally:
        backups.close()
        recorder.close()
        archive.close()
        store.close()


if __name__ == "__main__":
    main()
