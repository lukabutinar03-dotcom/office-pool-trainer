import shutil
import sqlite3

import pytest
from game_kinds import WPA_EDITION
from store import DB_NAME, Store, clean_name, migrations


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / DB_NAME)
    yield s
    s.close()


def test_migrations_run_once_and_the_database_uses_wal(tmp_path):
    path = tmp_path / "data" / DB_NAME  # the folder is made if needed
    store = Store(path)
    assert store.version == len(migrations()) >= 1
    store.add_player("Ana", now=1.0)
    store.close()
    again = Store(path)  # a restart (a deploy): nothing runs twice, nothing is lost
    assert again.version == len(migrations())
    assert [p.name for p in again.players()] == ["Ana"]
    assert again._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    again.close()


def test_a_failed_migration_leaves_no_trace(tmp_path):
    folder = tmp_path / "migrations"
    folder.mkdir()
    (folder / "0001-good.sql").write_text("CREATE TABLE a (x);", encoding="utf-8")
    (folder / "0002-bad.sql").write_text("CREATE TABLE b (x); NOT SQL;", encoding="utf-8")
    with pytest.raises(RuntimeError, match="0002-bad.sql"):
        Store(tmp_path / DB_NAME, folder)
    db = sqlite3.connect(tmp_path / DB_NAME)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 1
    assert db.execute("SELECT name FROM sqlite_master WHERE name = 'b'").fetchone() is None


def test_migrations_must_be_numbered_without_gaps(tmp_path):
    (tmp_path / "0001-a.sql").write_text("", encoding="utf-8")
    (tmp_path / "0003-c.sql").write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="0002"):
        migrations(tmp_path)


def test_a_database_from_before_any_kind_of_game_keeps_its_games(tmp_path):
    # 0004 makes games, taps and shots again without the kinds and balls in their CHECK rules.
    old = tmp_path / "old"
    old.mkdir()
    for path in migrations()[:3]:
        shutil.copy(path, old)
    store = Store(tmp_path / DB_NAME, old)
    ana, bor = (store.add_player(n, now=0.0).id for n in ("Ana", "Bor"))
    pool = store.start_game("8-ball", ana, bor, ana, now=1.0)
    store.add_tap(pool.id, "pot", ana, now=2.0)
    store.add_shot(pool.id, 1.5, 2.5)
    ended = store.end_game(pool.id, ana, now=3.0)
    snooker = store.start_game("snooker", ana, bor, bor, now=4.0)
    store.add_tap(snooker.id, "pot", bor, now=5.0, points=7, ball="black")
    store.add_tap(snooker.id, "foul", bor, now=6.0, points=4, foul_kind="other")
    store.close()

    store = Store(tmp_path / DB_NAME)
    assert store.version == len(migrations())
    assert store.game(pool.id) == ended and store.game(snooker.id) == snooker
    taps = [(t.action, t.points, t.ball) for t in store.taps(snooker.id)]
    assert taps == [("pot", 7, "black"), ("foul", 4, None)]
    assert store.shot_starts(pool.id) == [1.5]
    # A ball and a kind of game the old rules didn't know are kept; the other rules still hold.
    store._db.execute(
        "INSERT INTO games (kind, player1_id, player2_id, breaker_id, started_at) VALUES ('x', ?, ?, ?, 7)",
        (ana, bor, ana),
    )
    store.add_tap(snooker.id, "pot", bor, now=8.0, points=9, ball="gold")
    with pytest.raises(sqlite3.IntegrityError):
        store.add_tap(snooker.id, "pot", bor, now=9.0, points=-1)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_tap(999, "pot", bor, now=9.0)
    assert store._db.execute("PRAGMA foreign_key_check").fetchall() == []
    store.close()


def test_nine_ball_migration_keeps_eight_ball_events_and_undo_state(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    for path in migrations()[:5]:
        shutil.copy(path, old)
    path = tmp_path / DB_NAME
    with_old_schema = Store(path, old)
    ana, bor = (with_old_schema.add_player(name, now=0).id for name in ("Ana", "Bor"))
    game = with_old_schema.start_game("8-ball", ana, bor, ana, now=1, rulebook=WPA_EDITION)
    with_old_schema.add_rack_event(game.id, ana, "shot", {"potted": [2]})
    with_old_schema.add_rack_event(game.id, ana, "shot", {"potted": [3]})
    with_old_schema.undo_rack_event(game.id, with_old_schema.rack_events(game.id)[-1].id)
    with_old_schema.add_shot(game.id, 2, 3)
    saved_events = with_old_schema.rack_events(game.id)
    with_old_schema.close()

    upgraded = Store(path)
    try:
        assert upgraded.game(game.id) == game
        assert upgraded.rack_events(game.id) == saved_events
        assert upgraded.shot_starts(game.id) == [2]
        nine = upgraded.start_game("9-ball", ana, bor, bor, now=4, rulebook=WPA_EDITION)
        upgraded.add_rack_event(nine.id, bor, "push_out", {})
        assert upgraded.rack_events(nine.id)[0].player == bor
        assert upgraded.rack_events(nine.id)[0].action == "push_out"
        assert upgraded._db.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        upgraded.close()


def test_a_newer_database_is_not_opened_by_an_older_app(tmp_path):
    db = sqlite3.connect(tmp_path / DB_NAME)
    db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(RuntimeError, match="99"):
        Store(tmp_path / DB_NAME)


def test_player_names_are_cleaned_and_unique_ignoring_case(store):
    assert clean_name("  Jakša   Novak ") == "Jakša Novak"
    store.add_player("  Jakša   Novak ", now=1.0)
    for taken in ("jakša novak", "JAKŠA NOVAK"):  # casefold covers non-ASCII letters too
        with pytest.raises(ValueError, match="already"):
            store.add_player(taken, now=2.0)
    store.add_player("Ana", now=3.0)
    assert [p.name for p in store.players()] == ["Ana", "Jakša Novak"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 31])
def test_bad_names_are_refused(store, name):
    with pytest.raises(ValueError):
        store.add_player(name, now=1.0)


def test_a_failed_transaction_saves_nothing(store):
    with pytest.raises(RuntimeError), store.transaction():
        store.add_player("Ana", now=1.0)
        raise RuntimeError("boom")
    assert store.players() == []


def test_a_failed_commit_rolls_back_before_the_next_command(store):
    previous = store.add_player("Ana", now=1.0)
    with pytest.raises(sqlite3.IntegrityError), store.transaction():
        store._db.execute("PRAGMA defer_foreign_keys = ON")
        store.add_player("Bor", now=2.0)
        store.start_game("8-ball", previous.id, 999, previous.id, now=2.0)

    assert not store._db.in_transaction
    assert store.players() == [previous]
    with store.transaction():
        store.add_player("Cene", now=3.0)
    assert [player.name for player in store.players()] == ["Ana", "Cene"]


def test_games_and_wins_between_two_players(store):
    ana, bor, cene = (store.add_player(n, now=0.0).id for n in ("Ana", "Bor", "Cene"))
    g = store.start_game("8-ball", ana, bor, ana, now=100.0)
    assert store.current_game() == g and store.last_game() is None
    store.end_game(g.id, ana, now=400.0)
    store.end_game(store.start_game("8-ball", bor, ana, bor, now=500.0).id, bor, now=900.0)
    store.end_game(store.start_game("8-ball", ana, bor, ana, now=1000.0).id, ana, now=1100.0)
    store.end_game(store.start_game("8-ball", ana, bor, ana, now=1200.0).id, None, now=1300.0)  # no result
    store.end_game(store.start_game("9-ball", ana, bor, ana, now=1400.0).id, bor, now=1500.0)
    store.end_game(store.start_game("8-ball", ana, cene, ana, now=1600.0).id, cene, now=1700.0)
    assert store.current_game() is None
    assert store.last_game().winner == cene
    assert store.wins(ana, bor, "8-ball") == (2, 1)
    assert store.wins(bor, ana, "8-ball") == (1, 2)  # in the order asked
    assert store.wins(ana, bor) == (2, 2)  # every kind
    assert store.wins(ana, bor, "8-ball", since=950.0) == (1, 0)


def test_the_database_refuses_impossible_games(store):
    ana, bor = (store.add_player(n, now=0.0).id for n in ("Ana", "Bor"))
    with pytest.raises(sqlite3.IntegrityError):
        store.start_game("8-ball", ana, ana, ana, now=1.0)
    with pytest.raises(ValueError, match="darts"):
        store.start_game("darts", ana, bor, ana, now=1.0)
    with pytest.raises(sqlite3.IntegrityError):
        store.start_game("8-ball", ana, 999, ana, now=1.0)


def test_settings_have_a_default_until_saved(store):
    assert store.setting("sound") is None and store.setting("sound", "off") == "off"
    store.set_setting("sound", "on")
    store.set_setting("sound", "off")
    assert store.setting("sound", "on") == "off"
