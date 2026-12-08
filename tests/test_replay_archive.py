import asyncio
import sqlite3
import threading
from contextlib import closing

import numpy as np
from fastapi.testclient import TestClient
from feed import Feed
from frames import as_jpeg
from replay_archive import ReplayArchive
from shot_replay import Clip, ClipSettings, ShotReplay
from shots import Balls, Shot
from trails import Trails
from webapp import create_app, mjpeg_part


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

    for i in range(101):
        start = 2.0 * i
        now = start
        table.add_frame(table_first)
        stroke.add_frame(stroke_frame)
        now = start + 0.75
        table.add_frame(table_last)
        now = start + 1
        shots.add(Shot(start + 0.5, start + 0.75), now)
    archive.close()

    # Restart with empty buffers, a fresh monotonic clock and no configured stroke camera.
    now = 0.0
    table = Feed("table", lambda: None, delay=1, history=10, clock=clock)
    archive = ReplayArchive(database, (table,), clock=clock)
    shots = ShotReplay(clock=clock, trails=False)
    app = create_app(table, shots=shots, clock=clock, archive=archive)
    client = TestClient(app)
    try:
        assert [row["id"] for row in client.get("/api/shots/saved").json()] == list(range(101, 1, -1))
        assert client.post("/api/shots/saved/1").status_code == 404
        assert client.post("/api/shots/saved/2").json() == {"replaying": True}
        assert client.get("/api/status").json()["shots"]["replay"] == {
            "shot": 2,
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
    finally:
        archive.close()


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
