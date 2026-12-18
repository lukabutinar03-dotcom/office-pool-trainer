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
    crop_arg,
    make_feeds,
    make_table_feed,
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
    p.add_argument("--snooker-camera", help="optional snooker table camera: index, URL, video file or test")
    p.add_argument("--snooker-crop", type=crop_arg, help="cut the snooker image to x,y,w,h (camera pixels)")
    p.add_argument(
        "--snooker-rotate", type=int, default=0, choices=[0, 90, 180, 270], help="turn the snooker image"
    )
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
        help=f"the kind of game before the first one is played (default {KINDS[0]}); "
        "after that, the game being played or set up, or the last one",
    )
    add_shot_options(p)
    p.add_argument(
        "--no-trails",
        action="store_true",
        help="don't draw the balls' trails on shot replays (they cost the table PC some work during one)",
    )
    args = p.parse_args(argv)
    check_camera_options(p, args)
    check_shot_options(p, args)
    if (
        args.snooker_camera
        and args.camera.isdigit()
        and args.snooker_camera.isdigit()
        and int(args.camera) == int(args.snooker_camera)
    ):
        p.error("--snooker-camera needs a different device from --camera")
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
    data = Path(args.data)

    def shot_replay(camera_args: argparse.Namespace, lock_file: str) -> ShotReplay:
        locked = TableLock(shot, data / lock_file, table_camera_key(camera_args))
        return ShotReplay(ShotDetector(shot, locked), clip, history=args.history, trails=not args.no_trails)

    shots = shot_replay(args, TABLE_FILE)
    snooker_shots = None
    snooker = None
    if args.snooker_camera:
        snooker_args = argparse.Namespace(**vars(args))
        snooker_args.camera = args.snooker_camera
        snooker_args.crop = args.snooker_crop
        snooker_args.rotate = args.snooker_rotate
        snooker_args.straighten = None
        snooker_shots = shot_replay(snooker_args, "snooker-table.json")

    recorder = GameRecorder(data / "game-recordings")
    store = Store(data / DB_NAME)
    backups = ScoreBackups(store.path)
    games = Table(store, shots, default_kind=args.game, snooker_shots=snooker_shots)

    def watch_camera(camera: str, replay: ShotReplay) -> Callable[[float, Frame], None]:
        was_active = False

        def active() -> bool:
            return (games.kind() == "snooker") == (camera == "snooker")

        def on_frame(timestamp: float, frame: Frame) -> None:
            nonlocal was_active
            recorder.add_frame(timestamp, frame, camera=camera)
            if snooker_shots is None:
                replay.on_frame(timestamp, frame)
                return
            selected = active()
            if selected:
                if not was_active:
                    replay.detector.reset()
                replay.on_frame(timestamp, frame, active=active)
            was_active = selected

        return on_frame

    table, stroke = make_feeds(args, history=args.history, on_table_frame=watch_camera("pool", shots))
    if snooker_shots is not None:
        feed = make_table_feed(snooker_args, args.history, watch_camera("snooker", snooker_shots))
        snooker = (feed, snooker_shots)
    remote = remote_url(args.host, args.port, args.remote_url)
    quality = args.jpeg_quality or 85
    archive = ReplayArchive(
        Path(args.data) / ARCHIVE_NAME, (table, stroke) if stroke is not None else (table,),
        trails=shots.trails, jpeg_quality=quality,
    )  # fmt: skip
    app = create_app(
        table, stroke, fps=args.fps, jpeg_quality=quality, shots=shots, games=games,
        remote_url=remote, sounds=Path(args.sounds), archive=archive, recorder=recorder, snooker=snooker,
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
