import asyncio
import sqlite3
import threading
from contextlib import closing
from io import BytesIO

import av
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from feed import Feed
from frames import as_jpeg
from replay_archive import ReplayArchive, SavedReplay
from replay_export import stream_mp4
from shot_replay import Clip, ClipSettings, ShotReplay
from shots import Balls, Shot
from trails import Trails
from webapp import ReplayVideoResponse, create_app, mjpeg_part


def test_saves_every_clip_and_plays_history_after_restart(tmp_path):
    now = 0.0
    clock = lambda: now  # noqa: E731
    table = Feed("table", lambda: None, delay=1, history=10, clock=clock)
    stroke = Feed("stroke", lambda: None, delay=1, history=10, clock=clock)
    table_first = np.full((16, 16, 3), 30, dtype=np.uint8)
    table_last = np.full((16, 16, 3), 80, dtype=np.uint8)
    stroke_frame = np.full((16, 16, 3), 120, dtype=np.uint8)
    database = tmp_path / "replays.sqlite3"
    archive = ReplayArchive(database, (table, stroke), clock=clock)
    shots = ShotReplay(clip=ClipSettings(before=0.25, after=0.25), clock=clock, trails=False)
    create_app(table, stroke, shots=shots, clock=clock, archive=archive)

    keys = []
    for i in range(101):
        start = 2.0 * i
        now = start
        table.add_frame(table_first)
        stroke.add_frame(stroke_frame)
        now = start + 0.75
        table.add_frame(table_last)
        now = start + 1
        starting_balls = {90: 3, 93: 3, 94: 4, 95: 2, 96: 1}.get(i)
        shot = Shot(
            start + 0.5,
            start + 0.75,
            is_break=i in {0, 1, 2, 92, 98, 99, 100},
            starting_balls=starting_balls,
        )
        keys.append(shots.add(shot, now).key)
    archive.close()

    # Restart with empty buffers, a fresh monotonic clock and no configured stroke camera.
    now = 0.0
    table = Feed("table", lambda: None, delay=1, history=10, clock=clock)
    archive = ReplayArchive(database, (table,), clock=clock)
    shots = ShotReplay(clock=clock, trails=False)
    app = create_app(table, shots=shots, clock=clock, archive=archive)
    client = TestClient(app)
    try:
        clips = client.get("/api/shots/saved").json()
        assert [row["id"] for row in clips] == list(range(101, 1, -1))
        assert [row["id"] for row in clips if row["is_break"]] == [99, 93]
        assert [row["id"] for row in clips if row["is_last_shot"]] == [96, 91]
        assert client.post("/api/shots/saved/1").status_code == 404
        assert client.post("/api/shots/saved/2").json() == {"replaying": True}
        assert client.get("/api/status").json()["shots"]["replay"] == {
            "shot": 2,
            "started_at": 0.0,
            "position": 0.0,
            "duration": 0.75,
            "saved_feeds": ["stroke", "table"],
        }

        # Consume one chunk from the actual streaming response. The stream is intentionally endless.
        stream = next(route.endpoint for route in app.routes if route.path == "/stream/{name}/{view}")

        async def first_chunk(name):
            body = stream(name, "saved").body_iterator
            return await anext(body)

        assert asyncio.run(first_chunk("table")) == mjpeg_part(as_jpeg(table_first))
        assert asyncio.run(first_chunk("stroke")) == mjpeg_part(as_jpeg(stroke_frame))
        now = 0.51
        assert asyncio.run(first_chunk("table")) == mjpeg_part(as_jpeg(table_last))
        assert client.post("/api/shots/skip").json() == {"skipped": True}
        assert client.get("/api/status").json()["shots"]["replay"] is None
        assert client.post("/api/shots/replay").json() == {"replaying": True}
        assert client.get("/api/status").json()["shots"]["replay"]["shot"] == 101
        assert not shots.replay_by_key(keys[0])  # the deleted clip must not play another shot
        assert shots.replay_by_key(keys[1])
        assert client.get("/api/status").json()["shots"]["replay"]["shot"] == 2
    finally:
        archive.close()


@pytest.mark.parametrize("with_break_detection", [False, True])
def test_archive_upgrades_saved_clip_labels(tmp_path, with_break_detection):
    database = tmp_path / "replays.sqlite3"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "CREATE TABLE replays (id INTEGER PRIMARY KEY, recorded_at REAL NOT NULL, "
            "duration REAL NOT NULL, replay_key TEXT)"
        )
        db.execute("INSERT INTO replays VALUES (1, 123, 2, 'old-clip')")
        if with_break_detection:
            db.execute("ALTER TABLE replays ADD COLUMN is_break INTEGER NOT NULL DEFAULT 0")
            db.executemany("INSERT INTO replays VALUES (?, 123, 2, NULL, 1)", [(2,), (3,)])
    archive = ReplayArchive(database, ())
    try:
        clips = archive.list()
        assert [row["id"] for row in clips if row["is_break"]] == ([2] if with_break_detection else [])
        assert not any(row["is_last_shot"] for row in clips)
        assert archive.list()[-1]["recorded_at"] == 123.0
    finally:
        archive.close()


def test_duplicate_break_detection_is_suppressed_after_restart(tmp_path):
    database = tmp_path / "replays.sqlite3"
    table = Feed("table", lambda: None, delay=1, history=10, clock=lambda: 1.0)
    table.add_frame(np.zeros((16, 16, 3), dtype=np.uint8))
    archive = ReplayArchive(database, (table,))
    archive.record(Clip(1, 0, 1, is_break=True), 1)
    archive.close()
    archive = ReplayArchive(database, (table,))
    try:
        archive.record(Clip(1, 0, 1, is_break=True), 1)
    finally:
        archive.close()
    assert [(row["id"], row["is_break"], row["is_last_shot"]) for row in archive.list()] == [
        (2, False, False),
        (1, True, False),
    ]


@pytest.mark.parametrize("with_stroke", [False, True])
def test_export_downloads_timed_video_without_starting_playback(tmp_path, with_stroke):
    now = 0.0
    table = Feed("table", lambda: None, delay=1, history=10, clock=lambda: now)
    stroke = Feed("stroke", lambda: None, delay=1, history=10, clock=lambda: now)
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table, stroke))
    try:
        table.add_frame(np.full((32, 48, 3), 30, np.uint8))
        if with_stroke:
            stroke.add_frame(np.full((16, 16, 3), 200, np.uint8))
        now = 0.5
        table.add_frame(np.full((32, 48, 3), 120, np.uint8))
        archive.record(Clip(1, 0, 1), 1)
    finally:
        archive.close()

    client = TestClient(create_app(table, archive=archive))
    assert client.get("/api/shots/saved/2/export").status_code == 404
    response = client.get("/api/shots/saved/1/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["content-disposition"] == 'attachment; filename="shot-1.mp4"'
    assert client.get("/api/status").json()["shots"]["replay"] is None
    path = tmp_path / "download.mp4"
    path.write_bytes(response.content)
    with av.open(str(path)) as container:
        assert container.streams.video[0].codec_context.name == "h264"
    video = cv2.VideoCapture(str(path))
    try:
        assert video.get(cv2.CAP_PROP_FPS) == 30
        for i in range(30):
            ok, frame = video.read()
            assert ok
            assert frame.shape[:2] == ((32, 80) if with_stroke else (32, 48))
            assert frame[8, 8].mean() == pytest.approx(30 if i < 15 else 120, abs=8)
            if with_stroke:
                assert frame[8, 64].mean() == pytest.approx(200, abs=8)
        assert not video.read()[0]
    finally:
        video.release()


def test_selected_export_joins_only_checked_shots_in_recording_order(tmp_path):
    now = 0.0
    table = Feed("table", lambda: None, delay=1, history=10, clock=lambda: now)
    stroke = Feed("stroke", lambda: None, delay=1, history=10, clock=lambda: now)
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table, stroke))
    try:
        for shot, level, duration in [(1, 30, 0.5), (2, 80, 0.75), (3, 140, 0.25)]:
            now = shot * 2.0
            table_width = 32 if shot == 3 else 48
            table.add_frame(np.full((32, table_width, 3), level, np.uint8))
            if shot == 3:
                stroke.add_frame(np.full((16, 16, 3), 200, np.uint8))
            archive.record(Clip(shot, now, now + duration), now + duration)
    finally:
        archive.close()

    client = TestClient(create_app(table, archive=archive))
    path = "/api/shots/saved/export"
    for ids in ([], [1], [1, 1], [1, False], [1, 2**63]):
        assert client.post(path, json=ids).status_code == 422
    missing = client.post(path, json=[1, 4])
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Replay #4 is no longer available."}

    response = client.post(path, json=[3, 1])
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["content-disposition"] == 'attachment; filename="game-replays.mp4"'
    assert client.get("/api/status").json()["shots"]["replay"] is None
    with av.open(BytesIO(response.content)) as video:
        frames = list(video.decode(video=0))
    # Each clip is cut at its archived duration; inter-shot gaps and unchecked clips are omitted.
    assert len(frames) == 23
    assert [frame.time for frame in frames] == pytest.approx([i / 30 for i in range(len(frames))])
    for i, frame in enumerate(frames):
        image = frame.to_ndarray(format="bgr24")
        assert image.shape[:2] == (32, 80)
        assert image[8, 24].mean() == pytest.approx(30 if i < 15 else 140, abs=8)
        assert image[8, 2].mean() == pytest.approx(30 if i < 15 else 0, abs=8)
        assert image[8, 64].mean() == pytest.approx(0 if i < 15 else 200, abs=8)


@pytest.mark.parametrize("with_stroke", [False, True])
def test_saved_player_gets_smaller_video_with_the_same_timing(tmp_path, with_stroke):
    now = 0.0
    table = Feed("table", lambda: None, delay=1, history=10, clock=lambda: now)
    stroke = Feed("stroke", lambda: None, delay=1, history=10, clock=lambda: now)
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table, stroke))
    try:
        table.add_frame(np.full((1080, 1440, 3), 30, np.uint8))
        if with_stroke:
            stroke.add_frame(np.full((1080, 1080, 3), 200, np.uint8))
        now = 0.25
        table.add_frame(np.full((1080, 1440, 3), 120, np.uint8))
        archive.record(Clip(1, 0, 0.5), 1)
    finally:
        archive.close()

    client = TestClient(create_app(table, archive=archive))
    assert client.get("/api/shots/saved/2/playback").status_code == 404
    response = client.get("/api/shots/saved/1/playback")
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert "content-disposition" not in response.headers
    assert client.get("/api/status").json()["shots"]["replay"] is None

    with av.open(BytesIO(response.content)) as video:
        stream = video.streams.video[0]
        assert stream.codec_context.name == "h264"
        assert stream.codec_context.extradata[1:4].hex() == "42c02a"
        assert (stream.width, stream.height) == (1260 if with_stroke else 720, 540)
        timeline = []
        for frame in video.decode(stream):
            image = frame.to_ndarray(format="bgr24")
            timeline.append(frame.time)
            assert image[8, 8].mean() == pytest.approx(30 if frame.time < 0.25 else 120, abs=8)
            if with_stroke:
                assert image[8, 800].mean() == pytest.approx(200, abs=8)
        assert timeline == pytest.approx([i / 30 for i in range(15)])


def test_playback_sends_a_decodable_fragment_before_the_end():
    jpeg = as_jpeg(np.full((32, 48, 3), 30, np.uint8))
    replay = SavedReplay(1, 1, {"table": [(0, jpeg)]})

    with closing(stream_mp4(replay, {"table": jpeg})) as chunks:
        initial_video = next(chunks) + next(chunks)
        with av.open(BytesIO(initial_video)) as video:
            assert 0 < sum(1 for _ in video.decode(video=0)) <= 3


def test_streamed_replay_keeps_its_camera_timing_when_the_archive_rotates(tmp_path):
    archive = ReplayArchive(tmp_path / "replays.sqlite3", ())
    try:
        frames = [
            ("table", -0.5, b"pre-roll"),
            ("table", 0, b"start"),
            ("table", 0.125, b"next"),
            ("table", 0.5, b"end"),
            ("stroke", 0.25, b"stroke"),
        ]
        with archive._connect() as db, db:
            db.execute("INSERT INTO replays (id, recorded_at, duration) VALUES (1, 123, 1)")
            db.executemany("INSERT INTO frames VALUES (1, ?, ?, ?)", frames)

        saved = archive.load(1)
        assert saved is not None
        with archive.video_source(1) as video:
            with archive._connect() as db, db:
                db.execute("DELETE FROM replays WHERE id = 1")
            assert archive.load(1) is None
            assert video.samples == {"table": b"pre-roll", "stroke": b"stroke"}
            for position in (0, 0.1, 0.125, 0.5, 0.9):
                for feed in video.samples:
                    assert video.frame(feed, position) == saved.frame(feed, position)
    finally:
        archive.close()


def test_playback_closes_the_stream_on_disconnect():
    closed = False

    def chunks():
        nonlocal closed
        try:
            yield b"first fragment"
            yield b"next fragment"
        finally:
            closed = True

    async def disconnect_after_first_chunk():
        first_chunk = asyncio.Event()

        async def send(message):
            if message["type"] == "http.response.body":
                first_chunk.set()
                await asyncio.Future()

        async def receive():
            await first_chunk.wait()
            return {"type": "http.disconnect"}

        response = ReplayVideoResponse(chunks())
        await response({"type": "http"}, receive, send)
        assert closed

    asyncio.run(disconnect_after_first_chunk())


def test_playback_closes_after_encoding_finishes_when_request_is_cancelled():
    async def cancel_during_encoding():
        loop = asyncio.get_running_loop()
        encoding = asyncio.Event()
        release_encoder = threading.Event()
        closed = threading.Event()

        def chunks():
            try:
                yield b"first fragment"
                loop.call_soon_threadsafe(encoding.set)
                assert release_encoder.wait(5)
                yield b"next fragment"
            finally:
                closed.set()

        async def send(message):
            pass

        async def receive():
            await asyncio.Future()

        response = ReplayVideoResponse(chunks())
        scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
        request = asyncio.create_task(response(scope, receive, send))
        try:
            await asyncio.wait_for(encoding.wait(), timeout=5)
            request.cancel()
            await asyncio.sleep(0)
        finally:
            release_encoder.set()

        with pytest.raises(asyncio.CancelledError):
            await request
        assert closed.is_set()

    asyncio.run(cancel_during_encoding())


def test_replay_last_loads_its_saved_clip_after_buffer_expiry(tmp_path):
    now = 0.0
    table = Feed("table", lambda: None, delay=1, history=5, clock=lambda: now)
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table,), clock=lambda: now)
    shots = ShotReplay(clock=lambda: now, history=5)
    client = TestClient(create_app(table, shots=shots, clock=lambda: now, archive=archive))
    frame = np.full((16, 16, 3), 30, dtype=np.uint8)
    try:
        table.add_frame(frame)
        now = 2.0
        table.add_frame(frame)
        shots.add(Shot(1, 1.5), now)
    finally:
        archive.close()
    now = 10.0
    table.add_frame(np.full_like(frame, 120))
    assert table.item_at(0.0) is None
    assert client.post("/api/shots/replay").json() == {"replaying": True}
    assert shots.saved_frame("table", now) == as_jpeg(frame)
    # A newer clip with no saved footage must not play another shot in its place.
    shots._clip_listeners.clear()
    shots.add(Shot(6.0, 7.0), now)
    assert client.post("/api/shots/replay").json() == {"replaying": False}


def test_post_roll_is_captured_while_an_earlier_replay_is_writing(tmp_path, monkeypatch):
    now = 0.0
    clock = lambda: now  # noqa: E731
    table = Feed("table", lambda: None, delay=1, history=8, clock=clock)
    trails = Trails(keep=8)
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table,), clock=clock, trails=trails)
    writing = threading.Event()
    release_writer = threading.Event()
    post_roll_ready = threading.Event()
    captured = threading.Event()
    save, snapshot = archive._save, archive._snapshot
    first = np.zeros((32, 32, 3), dtype=np.uint8)
    last = np.full_like(first, 80)

    def block_first_write(clip, *args):
        if clip.number == 1:
            writing.set()
            release_writer.wait(10)
        save(clip, *args)

    def observe_capture(clip):
        result = snapshot(clip)
        if clip.number == 2:
            captured.set()
        return result

    monkeypatch.setattr(archive, "_save", block_first_write)
    monkeypatch.setattr(archive, "_snapshot", observe_capture)
    monkeypatch.setattr(archive._stopping, "wait", lambda _: post_roll_ready.wait(10))
    try:
        table.add_frame(first)
        archive.record(Clip(1, 0, 0.5), 0.5)
        assert writing.wait(5)
        now = 1.0
        table.add_frame(first)
        trails.add(now, Balls(np.array([[8, 16]]), 3, np.array([0.85]), 32))
        archive.record(Clip(2, 1, 2), 1.5)
        trails.add(1.08, Balls(np.array([[13, 16]]), 3, np.array([0.85]), 32))
        trails.add(1.16, Balls(np.array([[18, 16]]), 3, np.array([0.85]), 32))
        now = 1.25
        trails.add(now, Balls(np.array([[24, 16]]), 3, np.array([0.85]), 32))
        now = 2.0
        table.add_frame(last)
        post_roll_ready.set()
        assert captured.wait(5)
        expected = as_jpeg(trails.draw(last, trails.paths(1, 2)))
        assert expected != as_jpeg(last)

        now = 12.0
        table.add_frame(first)
        trails.add(now, Balls(np.array([[8, 16]]), 3, np.array([0.85]), 32))
        assert table.clip_frames(1, 2) == []
        assert trails.paths(1, 2) == []
    finally:
        post_roll_ready.set()
        release_writer.set()
        archive.close()

    replay = archive.load(2)
    assert replay is not None
    assert replay.frames["table"] == [(0.0, as_jpeg(first)), (1.0, expected)]


def test_replay_uses_stroke_frames_only_when_the_camera_was_available(tmp_path):
    now = 0.0
    clock = lambda: now  # noqa: E731
    table = Feed("table", lambda: None, delay=1, history=10, clock=clock)
    stroke = Feed("stroke", lambda: None, delay=1, history=10, clock=clock)
    frame = np.zeros((16, 16, 3), dtype=np.uint8)
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table, stroke), clock=clock)
    try:
        table.add_frame(frame)
        stroke.add_frame(frame)
        now = 1.0
        stroke._lost("disconnected")
        table.add_frame(frame)
        archive.record(Clip(1, 0.5, 1), now)
        now = 2.0
        table.add_frame(frame)
        archive.record(Clip(2, 1.5, 2), now)
    finally:
        archive.close()

    before_disconnect = archive.load(1)
    after_disconnect = archive.load(2)
    assert before_disconnect is not None and before_disconnect.frames["stroke"] == [(0.0, as_jpeg(frame))]
    assert after_disconnect is not None and set(after_disconnect.frames) == {"table"}


def test_failed_save_keeps_existing_replays(tmp_path):
    table = Feed("table", lambda: None, delay=1, history=10, clock=lambda: 1.0)
    table.add_frame(np.zeros((16, 16, 3), dtype=np.uint8))
    archive = ReplayArchive(tmp_path / "replays.sqlite3", (table,))
    shots = ShotReplay(trails=False)
    clip = shots.add(Shot(1.0, 1.5), 2.0)
    for _ in range(100):
        archive.record(clip, 2.0)
    archive.close()

    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("""CREATE TRIGGER reject_frame BEFORE INSERT ON frames
                      BEGIN SELECT RAISE(ABORT, 'test write failure'); END""")
    archive = ReplayArchive(archive.path, (table,))
    archive.record(clip, 2.0)
    archive.close()
    assert [row["id"] for row in archive.list()] == list(range(100, 0, -1))
