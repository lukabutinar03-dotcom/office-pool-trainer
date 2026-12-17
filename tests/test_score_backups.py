import json
import shutil
import sqlite3
from contextlib import closing
from datetime import date

import pytest
from score import score
from score_backups import KEEP, ScoreBackups
from store import DB_NAME, Store
from tournament import draw


def test_off_pc_snapshot_restores_committed_wal_scores_and_history(tmp_path):
    with closing(Store(tmp_path / "live" / DB_NAME)) as store:
        players = [store.add_player(name, now=1) for name in ("Ana", "Bor")]
        ana, bor = (player.id for player in players)
        game = store.start_game("snooker", ana, bor, ana, now=2)
        store.add_shot(game.id, 3, 5)
        store.add_tap(game.id, "pot", ana, now=4, points=7, ball="black")
        store.add_tap(game.id, "foul", bor, now=6, points=4, foul_kind="cue_ball")
        finished = store.end_game(game.id, ana, now=7)
        bracket = json.dumps(draw("snooker", [ana, bor]))
        store.set_setting("tournament", bracket)
        wanted = score(finished, store.shot_starts(game.id), store.taps(game.id))
        backups = ScoreBackups(store.path)
        off_pc = tmp_path / "off-pc"
        off_pc.mkdir()
        backups.copy_config.write_text(str(off_pc), encoding="utf-8")
        day = date(2026, 12, 17)

        assert store.path.with_suffix(".sqlite3-wal").stat().st_size > 0
        with store.transaction():
            store.add_player("Later", now=8)
            backups.save_today(day)
        # A restart on the same day preserves the first verified snapshot.
        backups = ScoreBackups(store.path)
        backups.save_today(day)
        backups.copy_off_pc()
        assert len(list(off_pc.iterdir())) == 1

    restore_folder = tmp_path / "restored"
    restore_folder.mkdir()
    restored_path = restore_folder / DB_NAME
    shutil.copyfile(off_pc / "pool-trainer-2026-12-17.sqlite3", restored_path)
    with closing(Store(restored_path)) as restored:
        assert restored.players() == players
        assert restored.last_game() == finished
        assert restored.setting("tournament") == bracket
        actual = score(restored.last_game(), restored.shot_starts(game.id), restored.taps(game.id))
        assert actual == wanted
        assert actual.side(ana).points == 11
        assert actual.side(bor).foul_kinds == {"cue_ball": 1}


def test_daily_rotation_keeps_the_latest_fourteen_snapshots(tmp_path):
    with closing(Store(tmp_path / DB_NAME)) as store:
        backups = ScoreBackups(store.path)
        for day in range(1, KEEP + 1):
            backups.save_today(date(2026, 12, day))
        unrelated = backups.folder / "notes.txt"
        unrelated.touch()
        backups.save_today(date(2026, 12, KEEP + 1))

    assert unrelated.exists()
    assert sorted(p.name for p in backups.folder.glob("*.sqlite3")) == [
        f"pool-trainer-2026-12-{day:02d}.sqlite3" for day in range(2, KEEP + 2)
    ]


def test_failed_copy_is_retried_without_replacing_existing_snapshots(tmp_path, monkeypatch):
    with closing(Store(tmp_path / DB_NAME)) as store:
        backups = ScoreBackups(store.path)
        day_one = "pool-trainer-2026-12-16.sqlite3"
        day_two = "pool-trainer-2026-12-17.sqlite3"
        off_pc = tmp_path / "off-pc"
        backups.copy_config.write_text(str(off_pc), encoding="utf-8")
        backups.save_today(date(2026, 12, 16))
        with pytest.raises(FileNotFoundError):
            backups.copy_off_pc()
        off_pc.mkdir()
        backups.copy_off_pc()
        backups.save_today(date(2026, 12, 17))

        with monkeypatch.context() as failed:
            failed.setattr(shutil, "copyfile", lambda _source, target: target.write_bytes(b"bad copy"))
            with pytest.raises(sqlite3.DatabaseError):
                backups.copy_off_pc()
        assert [p.name for p in off_pc.iterdir()] == [day_one]

        backups.copy_off_pc()
        assert sorted(p.name for p in off_pc.iterdir()) == [day_one, day_two]
        assert (off_pc / day_two).read_bytes() == (backups.folder / day_two).read_bytes()


def test_repairs_damaged_local_and_off_pc_snapshots(tmp_path):
    with closing(Store(tmp_path / DB_NAME)) as store:
        day = date(2026, 12, 17)
        name = f"pool-trainer-{day}.sqlite3"
        backups = ScoreBackups(store.path)
        off_pc = tmp_path / "off-pc"
        off_pc.mkdir()
        backups.copy_config.write_text(str(off_pc), encoding="utf-8")
        backups.save_today(day)
        backups.copy_off_pc()

        (backups.folder / name).write_bytes(b"damaged local snapshot")
        (off_pc / name).write_bytes(b"damaged copy")
        player = store.add_player("Ana", now=1)
        backups.save_today(day)
        backups.copy_off_pc()

        restored = tmp_path / "restored.sqlite3"
        shutil.copyfile(off_pc / name, restored)
        with closing(Store(restored)) as recovered:
            assert recovered.players() == [player]


def test_rotation_and_copy_skip_damaged_snapshots(tmp_path):
    with closing(Store(tmp_path / DB_NAME)) as store:
        backups = ScoreBackups(store.path)
        for day in range(1, KEEP):
            backups.save_today(date(2026, 12, day))
        damaged = backups.folder / f"pool-trainer-2026-12-{KEEP:02d}.sqlite3"
        damaged.write_bytes(b"damaged snapshot")
        backups.save_today(date(2026, 12, KEEP + 1))

        off_pc = tmp_path / "off-pc"
        off_pc.mkdir()
        backups.copy_config.write_text(str(off_pc), encoding="utf-8")
        backups.copy_off_pc()

        assert sorted(p.name for p in off_pc.iterdir()) == [
            f"pool-trainer-2026-12-{day:02d}.sqlite3" for day in (*range(1, KEEP), KEEP + 1)
        ]
