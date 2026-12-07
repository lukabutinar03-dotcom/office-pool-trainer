import asyncio
import sqlite3
from contextlib import closing

import numpy as np
from fastapi.testclient import TestClient
from feed import Feed
from frames import as_jpeg
from replay_archive import ReplayArchive
from shot_replay import ClipSettings, ShotReplay
from shots import Shot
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
    finally:
        archive.close()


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
