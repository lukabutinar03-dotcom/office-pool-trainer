import asyncio
import threading
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import av
import game_recording
import numpy as np
import pytest
from fastapi.testclient import TestClient
from frames import as_jpeg, decode
from game_recording import GameRecorder
from games import Table
from options import shot_settings
from shot_replay import ShotReplay
from shots import Shot
from store import Store
from web import ANY_HOST, parse_args, remote_url
from webapp import create_app, mjpeg, mjpeg_part, newest_frame, pick_item, shot_with_trails


class FakeFeed:
    def __init__(self, name: str, delay: float = 10.0):
        self.name, self.delay, self.error = name, delay, None
        self.live: bytes | None = None
        self.delayed: bytes | None = None
        self.buffered = 0.0
        self.history: dict[float, bytes] = {}
        self.started = self.stopped = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def live_item(self):
        return self.live

    def delayed_item(self, now: float):
        return self.delayed

    def item_at(self, t: float):
        return self.history.get(t)

    def buffered_seconds(self, now: float) -> float:
        return self.buffered


def test_switches_live_and_replay_feeds_when_choosing_snooker():
    pool, snooker = FakeFeed("table"), FakeFeed("table")
    pool.live, pool.delayed = b"pool live", b"pool replay"
    clock = lambda: 10.0  # noqa: E731
    pool_shots, snooker_shots = (ShotReplay(clock=clock, trails=False) for _ in range(2))
    app = create_app(pool, shots=pool_shots, snooker=(snooker, snooker_shots), clock=clock)
    stream = next(route.endpoint for route in app.routes if route.path == "/stream/{name}/{view}")

    async def picture(view, camera=None):
        body = stream("table", view, camera).body_iterator
        try:
            return await asyncio.wait_for(anext(body), timeout=1.0)
        finally:
            await body.aclose()

    with TestClient(app) as client:
        command_id = 0

        def command(action, **fields):
            nonlocal command_id
            command_id += 1
            body = {
                "id": f"command-{command_id}",
                "action": action,
                "version": client.get("/api/table").json()["version"],
                **fields,
            }
            assert client.post("/api/command", json=body).json()["ok"]

        assert pool.started and snooker.started
        assert asyncio.run(picture("live")) == mjpeg_part(pool.live)
        assert asyncio.run(picture("replay")) == mjpeg_part(pool.delayed)
        pool_shots.add(Shot(7.0, 9.0), 10.0)

        command("new_game")
        command("kind", kind="snooker")
        status = client.get("/api/status").json()
        assert status["camera"] == "snooker"
        assert not status["feeds"]["table"]["connected"]
        assert status["shots"]["replay"] is None

        snooker.live = b"snooker live"
        assert asyncio.run(picture("live", "snooker")) == mjpeg_part(snooker.live)
        assert not client.get("/api/status").json()["feeds"]["table"]["replay_ready"]
        snooker.delayed = b"snooker delayed"
        assert asyncio.run(picture("replay")) == mjpeg_part(snooker.delayed)
        clip = snooker_shots.add(Shot(7.0, 9.0), 10.0)
        snooker.history[clip.start] = b"snooker shot"
        assert asyncio.run(picture("shot", "snooker")) == mjpeg_part(b"snooker shot")
        assert client.post("/api/shots/skip").json()["skipped"]
        assert client.post("/api/shots/replay").json()["replaying"]

        command("kind", kind="9-ball")
        assert client.get("/api/status").json()["shots"]["replay"] is None
        assert asyncio.run(picture("live", "pool")) == mjpeg_part(pool.live)
        command("kind", kind="snooker")
        command("cancel")
        assert client.get("/api/status").json()["camera"] == "pool"
    assert pool.stopped and snooker.stopped


def test_pick_item_follows_the_screen_rules():
    feed = FakeFeed("table")
    assert pick_item(feed, "replay", 0) is None  # no signal
    feed.live = b"live"
    assert pick_item(feed, "replay", 0) == b"live"  # still buffering: live, the page shows a countdown
    feed.delayed = b"old"
    assert pick_item(feed, "replay", 0) == b"old"
    assert pick_item(feed, "live", 0) == b"live"
    feed.live = None
    assert pick_item(feed, "replay", 0) is None  # camera gone: no stale replay


def test_pick_item_for_a_shot_replay():
    feed = FakeFeed("table")
    feed.live, feed.history = b"live", {3.0: b"shot"}
    assert pick_item(feed, "shot", 10, shot_time=3.0) == b"shot"
    assert pick_item(feed, "shot", 10, shot_time=None) == b"live"  # nothing replayed: live
    assert pick_item(feed, "shot", 10, shot_time=1.0) == b"live"  # no longer kept: live


def test_mjpeg_sends_each_new_frame_once():
    a, b = b"jpeg-a", b"jpeg-b"
    items = iter([a, a, None, a, b])

    async def no_wait(_: float) -> None:
        pass

    async def first_two():
        stream = mjpeg(lambda: next(items, b), 0.01, sleep=no_wait)
        return [await anext(stream), await anext(stream)]

    assert asyncio.run(first_two()) == [mjpeg_part(a), mjpeg_part(b)]


def test_layout_shows_the_balls_found_on_the_newest_table_picture():
    from test_shots import STILL_BALLS, table

    feed = FakeFeed("table")
    shots = ShotReplay()
    with TestClient(create_app(feed, shots=shots)) as client:
        assert client.get("/api/layout").json() == {"connected": False}  # no signal
        frame = table(STILL_BALLS)
        feed.live = lambda: frame
        for i in range(3):
            shots.on_frame(i / 30, frame)
        layout = client.get("/api/layout").json()
    assert layout["connected"] and layout["cloth"] is not None
    assert len(layout["balls"]) == 3
    assert layout["game"]["name"] == "8-ball"  # the default kind
    assert {"cue", "3"} <= {b["ball"] for b in layout["balls"]}  # white and red; the dark blue isn't told
    assert len(layout["missing"]) == 16 - 2


def test_layout_keeps_the_cue_label_through_a_colour_change_and_camera_frame_race():
    from test_shots import RED, WHITE, table

    frame = table([(180, 160, WHITE), (330, 200, RED)])
    feed = FakeFeed("table")
    feed.live = lambda: frame
    shots = ShotReplay(trails=False)
    with TestClient(create_app(feed, shots=shots, clock=lambda: 0.10)) as client:
        for i in range(2):
            shots.on_frame(i / 30, frame)
        assert all(ball["ball"] != "cue" for ball in client.get("/api/layout").json()["balls"])
        shots.on_frame(2 / 30, frame)
        frame = table([(184, 160, (38, 158, 200)), (330, 200, RED)])
        # Feed.live already has the next frame, but the observation still belongs to the previous one.
        cue = next(ball for ball in client.get("/api/layout").json()["balls"] if ball["ball"] == "cue")
        assert cue["x"] == pytest.approx(180, abs=1)
        shots.on_frame(3 / 30, frame)
        cue = next(ball for ball in client.get("/api/layout").json()["balls"] if ball["ball"] == "cue")
        assert cue["x"] == pytest.approx(184, abs=1)


def test_layout_is_measured_on_the_raw_frame_not_the_jpeg():
    from test_shots import STILL_BALLS, table

    frame = table(STILL_BALLS)
    feed = FakeFeed("table")
    feed.live_item = lambda: b"not a jpeg"  # would fail to decode if it were used
    feed.live = lambda: frame
    assert newest_frame(feed) is frame
    feed.live = lambda: None  # a feed without a raw frame yet: the JPEG, decoded
    feed.live_item = lambda: as_jpeg(frame, 95)
    assert newest_frame(feed).shape == frame.shape
    feed.live_item = lambda: None
    assert newest_frame(feed) is None


def test_the_kind_of_game_before_the_first_one():
    assert parse_args([]).game == "8-ball"
    assert parse_args(["--game", "snooker"]).game == "snooker"
    with pytest.raises(SystemExit):
        parse_args(["--game", "bowls"])


def test_mjpeg_finishes_each_new_frame_on_a_worker_thread():
    a, b = b"jpeg-a", b"jpeg-b"
    items = iter([a, a, b])
    threads = []

    def finish(item: bytes) -> bytes:
        threads.append(threading.get_ident())
        return item.upper()

    async def no_wait(_: float) -> None:
        pass

    async def first_two():
        stream = mjpeg(lambda: next(items, b), 0.01, sleep=no_wait, finish=finish)
        return [await anext(stream), await anext(stream)]

    assert asyncio.run(first_two()) == [mjpeg_part(b"JPEG-A"), mjpeg_part(b"JPEG-B")]
    assert len(threads) == 2 and threading.get_ident() not in threads


def test_mjpeg_part_format():
    assert mjpeg_part(b"xyz") == b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\nxyz\r\n"


def test_as_jpeg_compresses_raw_frames_and_passes_jpeg_through():
    frame = np.full((16, 16, 3), 120, np.uint8)
    jpeg = as_jpeg(frame)
    assert jpeg[:2] == b"\xff\xd8" and abs(int(decode(jpeg).mean()) - 120) <= 2
    assert as_jpeg(jpeg) is jpeg


@pytest.fixture
def feeds():
    return FakeFeed("table", delay=5.0), FakeFeed("stroke", delay=5.0)


def test_status_reports_each_feed(feeds):
    table, stroke = feeds
    table.live, table.buffered = b"x", 2.04
    with TestClient(create_app(table, stroke)) as client:
        status = client.get("/api/status").json()
    assert status["delay"] == 5.0 and status["started"]
    assert status["shots"] == {"shots": 0, "moving": False, "balls": 0, "moving_balls": 0, "replay": None}
    expected = {"connected": True, "buffered": 2.0, "replay_ready": False, "error": None}
    assert status["feeds"]["table"] == expected
    assert status["feeds"]["stroke"]["connected"] is False


def test_status_without_stroke_camera(feeds):
    with TestClient(create_app(feeds[0])) as client:
        assert list(client.get("/api/status").json()["feeds"]) == ["table"]


def test_feeds_start_and_stop_with_the_server(feeds):
    table, stroke = feeds
    with TestClient(create_app(table, stroke)):
        assert table.started and stroke.started
    assert table.stopped and stroke.stopped


def test_pages_are_served_without_caching(feeds):
    with TestClient(create_app(*feeds)) as client:
        page = client.get("/screen")
        assert page.status_code == 200 and "screen.js" in page.text and "theme.css" in page.text
        assert page.headers["cache-control"] == "no-cache"
        remote = client.get("/")  # what the QR code opens on a phone
        assert remote.status_code == 200 and "remote.js" in remote.text and "theme.css" in remote.text
        assert remote.headers["cache-control"] == "no-cache"
        assert "effects.js" in page.text
        for name in ("screen.js", "effects.js", "remote.js", "remote.css", "theme.css"):
            assert client.get(f"/static/{name}").status_code == 200


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_shot_replay_status_skip_and_replay_last(feeds):
    clock = Clock()
    shots = ShotReplay(clock=clock)
    with TestClient(create_app(*feeds, clock=clock, shots=shots)) as client:
        assert client.post("/api/shots/replay").json() == {"replaying": False}  # no shot yet
        shots.add(Shot(10.0, 12.0), now=13.5)
        clock.now = 14.0
        replay = client.get("/api/status").json()["shots"]["replay"]
        assert replay == {"shot": 1, "started_at": 13.5, "position": 0.5, "duration": 3.5}
        assert client.post("/api/shots/skip").json() == {"skipped": True}
        assert client.get("/api/status").json()["shots"]["replay"] is None
        assert client.post("/api/shots/skip").json() == {"skipped": False}
        assert client.post("/api/shots/replay").json() == {"replaying": False}  # no buffered footage
        feeds[0].history[9.0] = b"shot frame"
        assert client.post("/api/shots/replay").json() == {"replaying": True}
        assert client.get("/api/status").json()["shots"]["replay"]["position"] == 0.0


class TrailShots:
    """Stands in for ShotReplay: replays the clip from 9.0, at 9.5 now; draws trails as (picture, moment)."""

    def __init__(self) -> None:
        self.replaying = True

    def moment(self, now: float):
        return (9.0, 9.5) if self.replaying else None

    def with_trails(self, item, moment):
        return item, moment


def test_trails_go_only_on_replayed_pictures_of_the_moment_they_show():
    feed, shots = FakeFeed("table"), TrailShots()
    next_item, finish = shot_with_trails(feed, shots, lambda: 20.0)
    assert next_item() is None  # no signal
    feed.live, feed.history = b"live", {9.5: b"old"}
    assert finish(next_item()) == (b"old", (9.0, 9.5))
    feed.history = {}  # the replayed moment is no longer kept: live, without trails
    assert finish(next_item()) == (b"live", None)
    shots.replaying = False
    feed.history = {9.5: b"old"}
    assert finish(next_item()) == (b"live", None)


@pytest.mark.parametrize(("name", "trails"), [("table", True), ("table", False), ("stroke", True)])
def test_shot_stream_resumes_live_frames_when_replay_ends(feeds, name, trails):
    feed = next(feed for feed in feeds if feed.name == name)
    clock = Clock()
    shots = ShotReplay(clock=clock, trails=trails)
    replay_start = as_jpeg(np.full((8, 8, 3), 50, np.uint8))
    replay_end = as_jpeg(np.full((8, 8, 3), 60, np.uint8))
    live = as_jpeg(np.full((8, 8, 3), 200, np.uint8))
    next_live = as_jpeg(np.full((8, 8, 3), 210, np.uint8))
    feed.live = live
    clip = shots.add(Shot(10.0, 12.0), now=13.5)
    feed.history = {clip.start: replay_start, clip.end: replay_end}
    clock.now = 13.5
    app = create_app(*feeds, clock=clock, shots=shots)
    route = next(r for r in app.routes if getattr(r, "path", "") == "/stream/{name}/{view}")
    stream = route.endpoint(name, "shot").body_iterator

    async def frames():
        assert await anext(stream) == mjpeg_part(replay_start)
        clock.now += clip.duration
        assert shots.status(clock.now)["replay"] is None
        assert await anext(stream) == mjpeg_part(live)
        feed.live = next_live
        assert await anext(stream) == mjpeg_part(next_live)

    asyncio.run(asyncio.wait_for(frames(), timeout=2))


@pytest.mark.parametrize(
    "path", ["/static/nope.js", "/static/..%2Fwebapp.py", "/stream/nope/live", "/stream/table/sideways"]
)
def test_unknown_paths_are_not_found(feeds, path):
    with TestClient(create_app(*feeds)) as client:
        assert client.get(path).status_code == 404


def test_web_args():
    args = parse_args(["--camera", "test", "--port", "8001"])
    assert (args.host, args.port, args.log_file, args.delay) == ("127.0.0.1", 8001, None, 10)
    assert args.data.endswith("data") and args.remote_url is None
    assert args.sounds == str(Path(args.data) / "sounds")
    assert parse_args(["--data", "d", "--sounds", "s"]).sounds == "s"
    assert (args.shot_move, args.shot_still, args.replay_longest, args.history) == (0.15, 1.5, 8, 20)
    assert args.shot_jitter == 1.0
    assert not args.no_trails
    args = parse_args(
        ["--shot-move", "0.3", "--cloth-hue", "8", "--ball-edge", "0", "--replay-before", "0", "--no-trails"]
        + ["--shot-jitter", "0"]
    )
    assert (args.shot_move, args.cloth_hue, args.ball_edge, args.replay_before) == (0.3, 8, 0.0, 0.0)
    assert args.no_trails
    shot, clip = shot_settings(args)
    assert (shot.move, shot.cloth_hue, shot.edge, shot.jitter, clip.before) == (0.3, 8, 0.0, 0.0, 0.0)


@pytest.mark.parametrize(
    "argv",
    [
        ["--port", "0"],
        ["--shot-move", "0"],
        ["--shot-jitter", "-1"],
        ["--cloth-hue", "100"],
        ["--cloth-shadow", "2"],
        ["--ball-min", "0.05", "--ball-max", "0.02"],
        ["--ball-edge", "0.6"],
        ["--ball-aspect", "0.5"],
        ["--ball-contrast", "0"],
        ["--ball-surround", "0.9"],
        ["--shot-still", "0"],
        ["--shot-width", "8"],
        ["--replay-after", "-1"],
        ["--shot-shortest", "5", "--shot-longest", "2"],
        ["--history", "5"],  # shorter than the longest replay
    ],
)
def test_bad_web_args_are_rejected(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)


class FakeWindow:
    def __init__(self, available: bool = True, found: int = 1):
        self.available, self.found = available, found
        self.calls: list[str] = []

    def minimise(self) -> int:
        self.calls.append("minimise")
        return self.found

    def close(self) -> int:
        self.calls.append("close")
        return self.found


LOCAL = ("127.0.0.1", 50000)
OFFICE_PC = ("10.77.0.50", 50000)
CONTROL = {"X-Screen-Control": "1"}


def test_recording_can_hide_trails_without_changing_the_replayed_frame(tmp_path, monkeypatch):
    table, clock = FakeFeed("table"), Clock()
    shots = ShotReplay(clock=clock)
    recorder = GameRecorder(tmp_path)
    table.live = b"live"
    clip = shots.add(Shot(10.0, 12.0), now=13.5)
    clock.now = 13.5
    table.history = {clip.start: b"first shot frame", clip.start + 1: b"second shot frame"}
    draw = Mock(return_value=b"frame with trails")
    monkeypatch.setattr(shots, "with_trails", draw)
    app = create_app(table, clock=clock, shots=shots, recorder=recorder)
    route = next(r for r in app.routes if getattr(r, "path", "") == "/stream/{name}/{view}")
    stream = route.endpoint("table", "shot").body_iterator

    async def frames():
        assert await anext(stream) == mjpeg_part(b"frame with trails")
        endpoint = "/api/game-recordings"
        with TestClient(app, client=LOCAL) as client:
            response = client.post(f"{endpoint}/start?show_replay_trails=false", headers=CONTROL)
            assert response.status_code == 200
            state = response.json()
            try:
                assert client.get(endpoint).json()["show_replay_trails"] is False
                assert client.post(f"{endpoint}/start", headers=CONTROL).status_code == 409
                clock.now += 1
                assert await anext(stream) == mjpeg_part(b"second shot frame")
                draw.assert_called_once_with(b"first shot frame", (clip.start, clip.start))
            finally:
                client.post(f"{endpoint}/{state['active']}/stop", headers=CONTROL)
                recorder.close()

        clock.now += 1
        table.history[clip.start + 2] = b"third shot frame"
        assert await anext(stream) == mjpeg_part(b"frame with trails")
        draw.assert_called_with(b"third shot frame", (clip.start, clip.start + 2))
        await stream.aclose()

    asyncio.run(asyncio.wait_for(frames(), timeout=2))


@pytest.mark.parametrize("client_addr", [LOCAL, OFFICE_PC])
def test_recording_endpoints_require_the_table_host(tmp_path, client_addr):
    table = FakeFeed("table")
    table.live = b"live"
    recorder = GameRecorder(tmp_path)
    app = create_app(table, recorder=recorder, remote_url="http://pool-table.example:80/")
    endpoint = "/api/game-recordings"
    with TestClient(app, base_url="http://10.77.0.10:8000", client=client_addr) as client:
        assert client.get(endpoint).status_code == 200
        assert client.get(endpoint, headers={"Host": "pool-table.example"}).status_code == 200
        for host in ("unrelated.example:8000", ""):
            headers = {**CONTROL, "Host": host}
            assert client.get(endpoint, headers=headers).status_code == 403
            assert client.post(f"{endpoint}/start", headers=headers).status_code == 403
            assert client.post(f"{endpoint}/123/stop", headers=headers).status_code == 403
            assert client.get(f"{endpoint}/game-123.mp4", headers=headers).status_code == 403
        assert recorder.status()["active"] is None


def test_game_export_keeps_footage_without_detected_shots(tmp_path):
    table = FakeFeed("table")
    shots = ShotReplay()
    recorder = GameRecorder(tmp_path)
    endpoint = "/api/game-recordings"
    app = create_app(table, shots=shots, recorder=recorder)
    with TestClient(app, base_url="http://10.77.0.10:8000", client=OFFICE_PC) as client:
        assert client.get("/api/table").json()["state"] == "idle"
        assert client.post(f"{endpoint}/start", headers=CONTROL).status_code == 409
        image = np.zeros((48, 64, 3), dtype=np.uint8)
        table.live = as_jpeg(image)
        assert client.post(f"{endpoint}/start").status_code == 403
        started = client.post(f"{endpoint}/start", headers=CONTROL).json()["active"]
        assert client.post(f"{endpoint}/start", headers=CONTROL).status_code == 409
        state = client.get(endpoint).json()
        assert state["active"] == started and state["can_download"] is False
        assert "recordings" not in state
        assert client.get(f"{endpoint}/game-{started}.mp4").status_code == 403

        now = time.monotonic()
        for offset, brightness in [(0, 0), (0.25, 100), (0.75, 200)]:
            recorder.add_frame(now + offset, np.full_like(image, brightness))

        assert not shots.status(now)["replay"]
        assert client.get("/api/table").json()["state"] == "idle"
        assert client.post(f"{endpoint}/{started}/stop").status_code == 403
        assert client.post(f"{endpoint}/{started}/stop", headers=CONTROL).status_code == 200
        recorder.close()
        assert client.get("/api/table").json()["state"] == "idle"
        assert "recordings" not in client.get(endpoint).json()
        assert client.get(f"{endpoint}/game-{started}.mp4").status_code == 403

    with TestClient(app, base_url="http://localhost:8000", client=LOCAL) as client:
        saved = client.get(endpoint).json()
        assert saved["active"] is None and saved["error"] is None
        assert saved["can_download"] is True
        (recording,) = saved["recordings"]
        assert recording["name"] == f"game-{started}.mp4"
        assert not recording["partial"]
        response = client.get(f"{endpoint}/{recording['name']}")
        assert response.status_code == 200 and response.headers["content-type"] == "video/mp4"
        assert "attachment" in response.headers["content-disposition"]
        with av.open(BytesIO(response.content)) as video:
            frames = list(video.decode(video=0))
        assert [frame.time for frame in frames] == pytest.approx([0, 0.25, 0.75])
        assert [frame.to_ndarray(format="bgr24").mean() for frame in frames] == pytest.approx(
            [0, 100, 200], abs=5
        )

    assert GameRecorder(tmp_path).recordings() == [recording]
    with TestClient(app, client=("192.0.2.1", 50000)) as remote:
        assert remote.get(endpoint).status_code == 403
        assert remote.post(f"{endpoint}/start", headers=CONTROL).status_code == 403
        assert remote.post(f"{endpoint}/{started}/stop", headers=CONTROL).status_code == 403
        assert remote.get(f"{endpoint}/{recording['name']}").status_code == 403


def test_game_recording_labels_a_camera_gap_as_partial(tmp_path):
    recorder = GameRecorder(tmp_path)
    assert recorder.start()
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    now = time.monotonic()
    recorder.add_frame(now, frame)
    recorder.add_frame(now + 3, frame)  # Simulate the camera returning after a gap.
    recorder.close()

    assert "camera stopped" in recorder.status()["error"]
    (recording,) = recorder.recordings()
    assert recording["partial"]
    with av.open(str(recorder.download(recording["name"]))) as video:
        assert len(list(video.decode(video=0))) == 1


def test_stopping_after_camera_disconnect_saves_a_partial_recording(tmp_path):
    table = FakeFeed("table")
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    table.live = as_jpeg(frame)
    recorder = GameRecorder(tmp_path)
    endpoint = "/api/game-recordings"
    with TestClient(create_app(table, recorder=recorder), client=LOCAL) as client:
        started = client.post(f"{endpoint}/start", headers=CONTROL).json()["active"]
        recorder.add_frame(time.monotonic(), frame)
        table.live = None

        assert client.post(f"{endpoint}/{started}/stop", headers=CONTROL).status_code == 200
        recorder.close()
        saved = client.get(endpoint).json()
        assert "camera stopped" in saved["error"]
        (recording,) = saved["recordings"]
        assert recording["name"] == f"game-{started}-partial.mp4"
        assert recording["partial"]


def test_low_disk_space_blocks_recording_and_preserves_partial_footage(tmp_path, monkeypatch):
    table = FakeFeed("table")
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    table.live = as_jpeg(frame)
    recorder = GameRecorder(tmp_path)
    endpoint = "/api/game-recordings"
    available = SimpleNamespace(free=game_recording.MIN_FREE_BYTES + game_recording.FINALIZE_HEADROOM_BYTES)
    reserve = SimpleNamespace(free=game_recording.MIN_FREE_BYTES)
    disk_usage = Mock(side_effect=[reserve, available, available, reserve, reserve])
    monkeypatch.setattr(game_recording, "disk_usage", disk_usage)

    with TestClient(create_app(table, recorder=recorder), client=LOCAL) as client:
        response = client.post(f"{endpoint}/start", headers=CONTROL)
        assert response.status_code == 507
        assert "Free up disk space" in response.json()["detail"]
        assert recorder.status()["active"] is None

        started = client.post(f"{endpoint}/start", headers=CONTROL).json()["active"]
        recorder.add_frame(time.monotonic(), frame)
        deadline = time.monotonic() + 2
        while recorder.status()["active"] is not None and time.monotonic() < deadline:
            time.sleep(0.01)
        finished = recorder.status()
        recorder.close()
        assert finished["active"] is None
        saved = client.get(endpoint).json()
        assert "disk space is low" in saved["error"]
        (recording,) = saved["recordings"]
        assert recording["name"] == f"game-{started}-partial.mp4"
        assert recording["partial"]
        response = client.get(f"{endpoint}/{recording['name']}")
        with av.open(BytesIO(response.content)) as video:
            assert len(list(video.decode(video=0))) == 1

        assert client.post(f"{endpoint}/start", headers=CONTROL).status_code == 507
        assert client.get(endpoint).json()["recordings"] == [recording]


@pytest.mark.parametrize("action", ["minimise", "close"])
def test_window_buttons_minimise_and_close_the_screen(feeds, action):
    window = FakeWindow()
    with TestClient(create_app(*feeds, window=window), client=LOCAL) as client:
        response = client.post(f"/api/window/{action}", headers=CONTROL)
    assert response.status_code == 200 and response.json() == {"windows": 1}
    assert window.calls == [action]


@pytest.mark.parametrize(
    ("client_addr", "headers", "action", "code"),
    [
        (("192.168.1.20", 50000), CONTROL, "close", 403),  # another computer on the network
        (LOCAL, {}, "close", 403),  # another web page: browsers can't add the header without asking first
        (LOCAL, CONTROL, "maximise", 404),
    ],
)
def test_window_actions_are_refused_from_elsewhere(feeds, client_addr, headers, action, code):
    window = FakeWindow()
    with TestClient(create_app(*feeds, window=window), client=client_addr) as client:
        assert client.post(f"/api/window/{action}", headers=headers).status_code == code
    assert window.calls == []


def test_window_actions_say_when_they_cannot_work(feeds):
    with TestClient(create_app(*feeds, window=FakeWindow(available=False)), client=LOCAL) as client:
        assert client.post("/api/window/close", headers=CONTROL).status_code == 501
        assert client.get("/api/status").json()["window_controls"] is False
    with TestClient(create_app(*feeds, window=FakeWindow(found=0)), client=LOCAL) as client:
        assert client.post("/api/window/close", headers=CONTROL).status_code == 404
        assert client.get("/api/status").json()["window_controls"] is True


# --- the remote


def command(client, action: str, version: int, command_id: str, **args):
    return client.post("/api/command", json={"id": command_id, "action": action, "version": version, **args})


def test_remote_commands_change_the_state_the_screen_shows(feeds):
    with TestClient(create_app(*feeds)) as client:
        status = client.get("/api/status").json()
        table = status["table"]
        assert table["state"] == "idle" and status["remote_url"] == "http://localhost:8000/"
        answer = command(client, "new_game", table["version"], "cmd-00000001").json()
        assert answer["ok"] and answer["view"]["state"] == "setup"
        assert answer["view"]["version"] == table["version"] + 1
        again = command(client, "new_game", table["version"], "cmd-00000001").json()
        assert again["repeat"] and again["view"]["version"] == table["version"] + 1  # counted once
        stale = command(client, "cancel", table["version"], "cmd-00000002").json()
        assert stale["conflict"] and stale["view"]["state"] == "setup"
        assert client.get("/api/status").json()["table"]["state"] == "setup"


@pytest.mark.parametrize("body", [{"action": "new_game"}, {"id": "cmd-00000001", "action": "fly"}])
def test_malformed_commands_are_bad_requests(feeds, body):
    with TestClient(create_app(*feeds)) as client:
        assert client.post("/api/command", json=body).status_code == 400


def test_remote_waits_for_a_change_or_answers_after_a_while(feeds):
    games = Table(Store(":memory:"))
    with TestClient(create_app(*feeds, games=games, wait_longest=0.3)) as client:
        first = client.get("/api/table").json()  # no version yet: at once
        assert first["started"] and first["version"] == games.version
        old = first["version"] - 1
        assert client.get(f"/api/table?after={old}").json()["version"] == games.version  # behind: at once
        same = client.get(f"/api/table?after={games.version}").json()  # nothing happens: after 0.3 s
        assert same["version"] == games.version
        games.command({"id": "sound-on-1", "action": "sound", "on": True})
        asked = time.monotonic()
        switched = client.get(f"/api/table?after={games.version}&settings=0").json()  # a settings change
        assert time.monotonic() - asked < 0.25  # at once, not after the wait
        assert switched["sound"] is True and switched["settings"] == 1


def test_qr_code_opens_the_remote(feeds):
    with TestClient(create_app(*feeds, remote_url="http://192.168.1.20:8000/")) as client:
        response = client.get("/qr.svg")
        assert response.status_code == 200 and response.headers["content-type"] == "image/svg+xml"
        assert response.text.startswith("<svg")
        assert client.get("/api/status").json()["remote_url"] == "http://192.168.1.20:8000/"


def test_own_sound_files_are_listed_and_served(feeds, tmp_path):
    (tmp_path / "foul.mp3").write_bytes(b"trombone")
    (tmp_path / "notes.txt").write_bytes(b"not a sound")
    clock = Clock()
    with TestClient(create_app(*feeds, clock=clock, sounds=tmp_path)) as client:
        urls = client.get("/api/status").json()["sounds"]
        assert list(urls) == ["foul"]
        sound = client.get(urls["foul"])
        assert sound.status_code == 200 and sound.content == b"trombone"
        assert sound.headers["content-type"] == "audio/mpeg"
        for path in ("/sounds/notes.txt", "/sounds/win.mp3", "/sounds/..%2Fnotes.txt"):
            assert client.get(path).status_code == 404
        (tmp_path / "win.wav").write_bytes(b"fanfare")
        assert list(client.get("/api/status").json()["sounds"]) == ["foul"]  # looked a moment ago
        clock.now += 2
        assert list(client.get("/api/status").json()["sounds"]) == ["foul", "win"]


def test_without_a_sounds_folder_the_screen_has_only_its_own(feeds):
    with TestClient(create_app(*feeds)) as client:
        assert client.get("/api/status").json()["sounds"] == {}
        assert client.get("/sounds/foul.mp3").status_code == 404


def test_remote_url():
    assert remote_url(ANY_HOST, 8000, find=lambda: "192.168.1.20") == "http://192.168.1.20:8000/"
    assert remote_url(ANY_HOST, 8000, find=lambda: None) == "http://localhost:8000/"
    assert remote_url("127.0.0.1", 8001) == "http://localhost:8001/"
    assert remote_url("10.0.0.5", 8000) == "http://10.0.0.5:8000/"
    assert remote_url(ANY_HOST, 8000, "http://pool.lan/") == "http://pool.lan/"
