"""The web screen's server: camera pictures as MJPEG streams, their status as JSON, and the screen page.

The page (`static/screen.html`) asks `/api/status` several times a second and decides what to show. Pictures
come from `/stream/<feed>/<view>`: an MJPEG stream, which a browser shows in a plain `<img>` and keeps
updating. The buffers already hold JPEG frames, so they are sent as they are. The views are `live`, `replay`
(the fixed delay of stage 1) and `shot` (the shot being replayed, see `shot_replay.py`, in step on every
camera, with the balls' trails drawn on the table camera's).

`/api/layout` is the virtual table: the cloth and the balls found in the newest table picture, told apart as
the balls of the game on the table (see `layout.py`), which the screen draws to check that every ball is
found and recognised.

The phone remote is `/` (`static/remote.html`). It sends commands to `/api/command` and waits for changes on
`/api/table?after=<version>&settings=<count>`, which answers as soon as the state's version or its settings
count moves on (or after a while with the same view). The screen gets the same view in `/api/status`, and
`/qr.svg` is the QR code that opens the remote.

`/sounds/<file>` serves sound files of your own from the sounds folder (`sounds.py`); `/api/status` lists
them.
"""

from __future__ import annotations

import asyncio
import errno
import io
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
from ipaddress import ip_address, ip_network
from pathlib import Path
from tempfile import TemporaryFile
from typing import Annotated, Protocol
from urllib.parse import urlsplit

import segno
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from frames import Frame, as_jpeg, decode
from game_kinds import GAME_KINDS
from game_recording import LOW_DISK_SPACE, GameRecorder
from games import Table
from layout import CueIdentity, table_layout
from pydantic import StrictInt
from replay_archive import REPLAY_LIMIT, MissingReplay, ReplayArchive, SavedReplay
from replay_export import export_mp4, stream_mp4, write_mp4
from shot_replay import ShotReplay
from sounds import TYPES, find_sounds, sound_urls
from starlette.background import BackgroundTask
from store import Store
from window import ScreenWindow

STATIC = Path(__file__).parent / "static"
BOUNDARY = "frame"
VIEWS = ("live", "replay", "shot")
NO_CACHE = {"Cache-Control": "no-cache"}  # pick up new page code right after a deploy
WINDOW_ACTIONS = ("minimise", "close")
LOCAL_HOSTS = frozenset({"127.0.0.1", "::1"})
RECORDING_NETWORKS = tuple(
    ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)
CONTROL_HEADER = "X-Screen-Control"
WAIT_LONGEST = 20.0  # seconds a remote's /api/table waits for a change before answering with the same view
WAIT_STEP = 0.1
SOUNDS_LOOK_EVERY = 2.0  # seconds between looks in the sounds folder, so a file put there is found soon

Item = Frame | bytes


class ScreenWindowControl(Protocol):
    """What the web app needs to minimise or close the screen's browser window (see window.ScreenWindow)."""

    available: bool

    def minimise(self) -> int: ...

    def close(self) -> int: ...


class StreamFeed(Protocol):
    """What the web screen needs from a camera feed (see feed.Feed)."""

    name: str
    delay: float
    error: str | None

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def live_item(self) -> Item | None: ...

    def delayed_item(self, now: float) -> Item | None: ...

    def item_at(self, t: float) -> Item | None: ...

    def buffered_seconds(self, now: float) -> float: ...
    def clip_frames(self, start: float, end: float) -> list[tuple[float, Item]]: ...


def newest_frame(feed: StreamFeed) -> Frame | None:
    """The newest picture as the shot detector saw it: the feed's raw frame when it keeps one
    (`feed.Feed.live`), else its buffered item decoded (JPEG unless `jpeg_quality` is 0, whose colours bleed
    a little). None while the camera is not delivering."""
    live = getattr(feed, "live", None)
    frame = live() if callable(live) else None
    if frame is not None:
        return frame
    item = feed.live_item()
    return None if item is None else decode(item)


def pick_item(feed: StreamFeed, view: str, now: float, shot_time: float | None = None) -> Item | None:
    """The frame to send for `view`, or None when the camera has nothing (NO SIGNAL).

    `live` is the newest frame. `replay` is the frame from `delay` seconds ago, or the newest one while the
    replay buffer fills up, so the picture never freezes; the page shows a countdown meanwhile. `shot` is the
    frame from `shot_time` (the moment of the shot replay being shown), or the newest one when no shot is
    being replayed or that moment is no longer kept.
    """
    live = feed.live_item()
    if live is None or view == "live":
        return live
    if view == "shot":
        old = None if shot_time is None else feed.item_at(shot_time)
    else:
        old = feed.delayed_item(now)
    return live if old is None else old


def shot_with_trails(
    feed: StreamFeed,
    shots: ShotReplay,
    clock: Callable[[], float],
    recorder: GameRecorder | None = None,
    camera: str = "pool",
) -> tuple[Callable[[], Item | None], Callable[[Item], Item]]:
    """`next_item` and `finish` for `mjpeg`: the table camera's `shot` view (see `pick_item`) with the balls'
    trails drawn on it. `next_item` remembers which moment of the replay the picture it picked shows, and
    `finish` draws the trails up to that moment, so picture and trails always match. The live picture shown
    when no shot is replayed, or when its pictures are no longer kept, gets no trails."""
    shown: list[tuple[float, float] | None] = [None]

    def next_item() -> Item | None:
        live = feed.live_item()
        moment = shots.moment(clock())
        old = None if live is None or moment is None else feed.item_at(moment[1])
        shown[0] = None if old is None else moment
        return live if old is None else old

    def finish(item: Item) -> Item:
        if recorder is not None and recorder.hides_replay_trails(camera):
            return item
        return shots.with_trails(item, shown[0])

    return next_item, finish


def mjpeg_part(jpeg: bytes) -> bytes:
    head = f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n"
    return head.encode() + jpeg + b"\r\n"


def finished_jpeg(item: Item, finish: Callable[[Item], Item], jpeg_quality: int) -> bytes:
    return as_jpeg(finish(item), jpeg_quality)


async def mjpeg(
    next_item: Callable[[], Item | None],
    interval: float,
    jpeg_quality: int = 85,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    finish: Callable[[Item], Item] | None = None,
) -> AsyncIterator[bytes]:
    """Endless MJPEG stream: every `interval` seconds, send the current frame if it is a new one.

    `finish` changes each frame before it is sent (the trails on a shot replay). It is called with the frame
    `next_item` has just given, before `next_item` is called again. It decodes and encodes a picture, so it
    runs on a worker thread, where it does not hold up the other streams."""
    last: Item | None = None
    while True:
        item = next_item()
        if item is not None and item is not last:
            last = item
            if finish is None:
                yield mjpeg_part(as_jpeg(item, jpeg_quality))
            else:
                yield mjpeg_part(await asyncio.to_thread(finished_jpeg, item, finish, jpeg_quality))
        await sleep(interval)


def feed_status(feed: StreamFeed, now: float) -> dict:
    return {
        "connected": feed.live_item() is not None,
        "buffered": round(feed.buffered_seconds(now), 1),
        "replay_ready": feed.delayed_item(now) is not None,
        "error": feed.error,
    }


def qr_svg(text: str) -> bytes:
    """A QR code for `text`, black on white, as an SVG that scales to any size."""
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="svg", border=2, xmldecl=False, omitsize=True)
    return out.getvalue()


def create_app(
    table: StreamFeed,
    stroke: StreamFeed | None = None,
    fps: int = 30,
    jpeg_quality: int = 85,
    clock: Callable[[], float] = time.monotonic,
    shots: ShotReplay | None = None,
    window: ScreenWindowControl | None = None,
    games: Table | None = None,
    remote_url: str = "http://localhost:8000/",
    wait_longest: float = WAIT_LONGEST,
    sounds: Path | None = None,
    archive: ReplayArchive | None = None,
    recorder: GameRecorder | None = None,
    snooker: tuple[StreamFeed, ShotReplay] | None = None,
) -> FastAPI:
    """Build the web app. The feeds are started when the server starts and stopped when it stops.

    `shots` replays the shots detected on the table feed; it must be watching that feed's frames (see
    `web.py`). Without it, no shots are replayed. `games` is the game state with its database; without it,
    games are kept in memory only. `remote_url` is where phones open the remote (the QR code). `sounds` is
    the folder of sound files of your own; without it, the screen only has its own sounds.
    """
    shots = shots or ShotReplay(clock=clock)
    cameras = {"pool": (table, shots)}
    if snooker is not None:
        cameras["snooker"] = snooker
    shots.replay_sources(
        lambda t: table.item_at(t) is not None,
        archive.load_last if archive else None,
        archive.load_key if archive else None,
    )
    if archive is not None:
        shots.add_clip_listener(archive.record)
    if snooker is not None:
        snooker_feed, snooker_shots = snooker
        snooker_shots.replay_sources(
            lambda t: snooker_feed.item_at(t) is not None,
            partial(archive.load_last, camera="snooker") if archive else None,
            archive.load_key if archive else None,
        )
        if archive is not None:
            snooker_feeds = (snooker_feed, stroke) if stroke is not None else (snooker_feed,)
            snooker_shots.add_clip_listener(
                partial(archive.record, camera="snooker", feeds=snooker_feeds, trails=snooker_shots.trails)
            )
    window = window if window is not None else ScreenWindow()
    games = (
        games
        if games is not None
        else Table(Store(":memory:"), shots, snooker_shots=snooker[1] if snooker else None)
    )
    qr = qr_svg(remote_url)
    remote = urlsplit(remote_url)
    default_port = ":443" if remote.scheme == "https" else ":80"
    remote_authority = remote.netloc.lower()
    remote_hosts = {remote_authority, remote_authority.removesuffix(default_port)} - {""}
    feeds = [feed for feed, _ in cameras.values()]
    if stroke is not None:
        feeds.append(stroke)
    started = uuid.uuid4().hex  # changes on every restart, so the page knows to reload itself
    static_files = {p.name: p for p in STATIC.iterdir() if p.is_file()}
    interval = 1.0 / (2 * max(1, fps))  # look twice per camera frame, so frames go out with little delay
    looked: dict = {"at": None, "found": {}}

    def camera_for(kind: str) -> str:
        return "snooker" if snooker is not None and kind == "snooker" else "pool"

    def own_sounds() -> dict[str, Path]:
        """The sounds folder's files, looked up again at most every few seconds (the status is asked for
        several times a second)."""
        now = clock()
        if looked["at"] is None or now - looked["at"] >= SOUNDS_LOOK_EVERY:
            looked["at"], looked["found"] = now, find_sounds(sounds)
        return looked["found"]

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        for f in feeds:
            f.start()
        yield
        for f in feeds:
            f.stop()

    app = FastAPI(title="Office pool trainer", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.get("/", include_in_schema=False)
    def remote() -> FileResponse:
        return FileResponse(STATIC / "remote.html", headers=NO_CACHE)

    @app.get("/screen", include_in_schema=False)
    def screen() -> FileResponse:
        return FileResponse(STATIC / "screen.html", headers=NO_CACHE)

    @app.get("/static/{name}", include_in_schema=False)
    def static(name: str) -> FileResponse:
        path = static_files.get(name)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, headers=NO_CACHE)

    @app.get("/api/status")
    def status() -> dict:
        now = clock()
        table_view = games.view()
        camera = camera_for(table_view["kind"])
        feed, replay = cameras[camera]
        statuses = {"table": feed_status(feed, now)}
        if stroke is not None:
            statuses["stroke"] = feed_status(stroke, now)
        return {
            "started": started,
            "delay": feed.delay,
            "feeds": statuses,
            "camera": camera,
            "shots": replay.status(now),
            "window_controls": window.available,
            "table": table_view,
            "remote_url": remote_url,
            "sounds": sound_urls(own_sounds()),
        }

    @app.get("/api/layout")
    def layout() -> dict:
        """The virtual table: the cloth and the balls the shot detector finds in the newest table picture,
        told apart as the balls of the game on the table. A plain function, so FastAPI runs it on a worker
        thread and the streams don't wait for it. Measured on the raw frame, like the detector, not the
        JPEG."""
        kind_name = games.kind()
        feed, replay = cameras[camera_for(kind_name)]
        frame = newest_frame(feed)
        if frame is None:
            return {"connected": False}
        kind = GAME_KINDS.get(kind_name)  # None for a game of a kind no longer known: balls not told
        detector = replay.detector
        observation = replay.table_observation(frame, clock())
        if observation is None:
            layout = table_layout(frame, detector.settings, kind, detector.table.area, cue=CueIdentity(None))
        else:
            layout = table_layout(
                observation.frame,
                detector.settings,
                kind,
                observation.table,
                detections=observation.balls,
                cue=CueIdentity(observation.cue),
            )
        return {"connected": True, **layout}

    @app.get("/api/table")
    async def table_view(after: int | None = None, settings: int | None = None) -> dict:
        """The game state for the remote. With `after`, waits until the version is a different one (or, with
        `settings`, the settings count), at most `wait_longest` seconds, so a phone sees a change at once
        without asking many times a second."""
        if after is not None:
            waited = 0.0
            while (
                games.version == after
                and (settings is None or games.settings == settings)
                and waited < wait_longest
            ):
                await asyncio.sleep(WAIT_STEP)
                waited += WAIT_STEP
        return {"started": started, **games.view()}

    @app.post("/api/command")
    def command(body: dict = Body(...)) -> dict:  # noqa: B008
        """A tap on a remote. See games.Table.command for the answer; the current view comes with it."""
        try:
            answer = games.command(body)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return {**answer, "view": {"started": started, **games.view()}}

    @app.get("/sounds/{name}", include_in_schema=False)
    def sound_file(name: str) -> FileResponse:
        # Only the files the folder has for a moment: never any other path.
        path = next((p for p in find_sounds(sounds).values() if p.name == name), None)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type=TYPES[path.suffix], headers=NO_CACHE)

    @app.get("/qr.svg", include_in_schema=False)
    def qr_code() -> Response:
        return Response(qr, media_type="image/svg+xml")

    @app.post("/api/shots/replay")
    def replay_last_shot() -> dict:
        """Play the last shot again (for a missed or skipped replay)."""
        return {"replaying": cameras[camera_for(games.kind())][1].replay_last()}

    @app.post("/api/shots/skip")
    def skip_replay() -> dict:
        """Stop the shot replay and go back to live (for a wrong detection)."""
        return {"skipped": cameras[camera_for(games.kind())][1].skip()}

    @app.get("/api/shots/saved")
    def saved_replays() -> list[dict]:
        return archive.list() if archive is not None else []

    def load_saved_replay(replay_id: int) -> SavedReplay:
        replay = archive.load(replay_id) if archive is not None and 0 < replay_id < 2**63 else None
        if replay is None:
            raise HTTPException(404, "This replay is no longer available.")
        return replay

    @app.get("/api/shots/saved/{replay_id}/playback")
    def saved_replay_video(replay_id: int) -> StreamingResponse:
        return StreamingResponse(stream_mp4(load_saved_replay(replay_id)), media_type="video/mp4")

    @app.get("/api/shots/saved/{replay_id}/export")
    def export_saved_replay(replay_id: int) -> Response:
        return Response(
            export_mp4(load_saved_replay(replay_id)),
            media_type="video/mp4",
            headers={"Content-Disposition": f'attachment; filename="shot-{replay_id}.mp4"'},
        )

    @app.post("/api/shots/saved/export")
    def export_selected_replays(
        replay_ids: Annotated[list[StrictInt], Body(min_length=2, max_length=REPLAY_LIMIT)],
    ) -> StreamingResponse:
        if len(set(replay_ids)) != len(replay_ids) or any(not 0 < shot < 2**63 for shot in replay_ids):
            raise HTTPException(422, "Select distinct saved shots.")
        if archive is None:
            raise HTTPException(404, "Saved replays are unavailable.")

        # Write a seekable MP4 without holding the completed game video in memory.
        output = TemporaryFile()
        try:
            with archive.selection(replay_ids) as (samples, replays):
                write_mp4(output, replays, samples)
            size = output.tell()
            output.seek(0)
        except MissingReplay as error:
            output.close()
            raise HTTPException(404, f"Replay #{error.args[0]} is no longer available.") from error
        except BaseException:
            output.close()
            raise

        return StreamingResponse(
            iter(lambda: output.read(256 * 1024), b""),
            media_type="video/mp4",
            headers={
                "Content-Disposition": 'attachment; filename="game-replays.mp4"',
                "Content-Length": str(size),
            },
            background=BackgroundTask(output.close),
        )

    @app.post("/api/shots/saved/{replay_id}")
    def play_saved_replay(replay_id: int) -> dict:
        cameras[camera_for(games.kind())][1].play_saved(load_saved_replay(replay_id))
        return {"replaying": True}

    def recording_controls(request: Request) -> GameRecorder:
        host = request.client.host if request.client else ""
        # A browser must use the table's address, even when DNS points another name here.
        allowed = remote_hosts.copy()
        if server := request.scope.get("server"):
            server_host, port = server
            authority = f"[{server_host}]" if ":" in server_host else server_host.lower()
            allowed.update((authority, f"{authority}:{port}"))
            if host in LOCAL_HOSTS:
                allowed.update(("localhost", f"localhost:{port}"))
        authorities = request.headers.getlist("host")
        if len(authorities) != 1 or authorities[0].lower() not in allowed:
            raise HTTPException(403, "Open recording controls using the table's address.")
        if host not in LOCAL_HOSTS:
            try:
                address = ip_address(host)
            except ValueError:
                address = None
            if address is None or not any(address in network for network in RECORDING_NETWORKS):
                raise HTTPException(403, "Recording controls are available on the office network.")
        if request.method == "POST" and request.headers.get(CONTROL_HEADER) != "1":
            raise HTTPException(403, f"missing {CONTROL_HEADER} header")
        if recorder is None:
            raise HTTPException(404, "Game recording is unavailable.")
        return recorder

    @app.get("/api/game-recordings")
    def game_recordings(request: Request, include_files: bool = True) -> dict:
        recording = recording_controls(request)
        state = recording.status()
        state["can_download"] = request.client is not None and request.client.host in LOCAL_HOSTS
        if include_files and state["can_download"]:
            state["recordings"] = recording.recordings()
        return state

    @app.post("/api/game-recordings/start")
    def start_game_recording(request: Request, show_replay_trails: bool = True) -> dict:
        recording = recording_controls(request)
        camera = camera_for(games.kind())
        if cameras[camera][0].live_item() is None:
            raise HTTPException(409, "Wait for the table camera to reconnect.")
        try:
            if not recording.start(show_replay_trails=show_replay_trails, camera=camera):
                raise HTTPException(409, "A game recording is already in progress.")
        except OSError as error:
            if error.errno == errno.ENOSPC:
                raise HTTPException(507, LOW_DISK_SPACE) from error
            raise HTTPException(500, "Could not open the game recordings folder.") from error
        return recording.status()

    @app.post("/api/game-recordings/{recording_id}/stop")
    def stop_game_recording(recording_id: str, request: Request) -> dict:
        recording = recording_controls(request)
        feed = cameras[recording.camera][0]
        if not recording.stop(recording_id, camera_connected=feed.live_item() is not None):
            raise HTTPException(409, "That game recording has already ended.")
        return recording.status()

    @app.get("/api/game-recordings/{name}")
    def export_game_recording(name: str, request: Request) -> FileResponse:
        if request.client is None or request.client.host not in LOCAL_HOSTS:
            raise HTTPException(403, "Download recordings on the table PC.")
        path = recording_controls(request).download(name)
        if path is None:
            raise HTTPException(404, "This recording is unavailable.")
        return FileResponse(path, filename=path.name, media_type="video/mp4")

    @app.post("/api/window/{action}")
    def window_action(action: str, request: Request) -> dict:
        # Only the screen itself, on this PC. The custom header keeps other web pages out: a browser asks
        # this server first before sending it from another site, and the server never says yes.
        if action not in WINDOW_ACTIONS:
            raise HTTPException(404)
        if request.client is None or request.client.host not in LOCAL_HOSTS:
            raise HTTPException(403, "only from the table PC")
        if request.headers.get(CONTROL_HEADER) != "1":
            raise HTTPException(403, f"missing {CONTROL_HEADER} header")
        if not window.available:
            raise HTTPException(501, "window controls only work on Windows")
        found = getattr(window, action)()
        if not found:
            raise HTTPException(404, "screen window not found")
        return {"windows": found}

    @app.get("/stream/{name}/{view}")
    def stream(name: str, view: str, camera: str | None = None) -> StreamingResponse:
        camera = camera_for(games.kind()) if camera is None else camera
        if camera not in cameras:
            raise HTTPException(404)
        table_feed, replay = cameras[camera]
        feed = table_feed if name == "table" else stroke if name == "stroke" else None
        finish = None
        if view == "saved" and name in ("table", "stroke") and archive is not None:

            def next_item() -> Item | None:
                return replay.saved_frame(name, clock())
        else:
            if feed is None or view not in VIEWS:
                raise HTTPException(404)

            def next_item() -> Item | None:
                now = clock()
                return pick_item(feed, view, now, replay.frame_time(now))

            if feed is table_feed and view == "shot" and replay.trails is not None:
                next_item, finish = shot_with_trails(feed, replay, clock, recorder, camera)
        frames = mjpeg(next_item, interval, jpeg_quality, finish=finish)
        return StreamingResponse(
            frames, media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}", headers=NO_CACHE
        )

    return app
