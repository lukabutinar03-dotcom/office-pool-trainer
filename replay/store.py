"""The database: players, games, their taps and shots, and remote commands, in SQLite (decision record 0002,
point 8).

The file lives outside the folder a deploy replaces (`--data`). Changes to the layout are the numbered SQL
scripts in `migrations/`, applied in order at start-up; `PRAGMA user_version` remembers how many have run.
WAL mode lets the screen read while a phone writes. Every remote command runs in one transaction
(`transaction()`), so a half-applied command cannot happen.

Names and results live only here, never in git.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from game_kinds import GAME_KINDS, game_kind

MIGRATIONS = Path(__file__).parent / "migrations"
DB_NAME = "pool-trainer.sqlite3"
NAME_LONGEST = 30


@dataclass(frozen=True)
class Player:
    id: int
    name: str


@dataclass(frozen=True)
class Game:
    id: int
    kind: str
    player1: int
    player2: int
    breaker: int
    started_at: float
    ended_at: float | None = None
    winner: int | None = None
    rulebook: str | None = None
    result_only: bool = False

    @property
    def players(self) -> tuple[int, int]:
        return self.player1, self.player2

    @property
    def rack_engine(self) -> str | None:
        return game_kind(self.kind).rack_engine if self.rulebook else None

    def opponent(self, player: int) -> int:
        return self.player2 if player == self.player1 else self.player1


@dataclass(frozen=True)
class Tap:
    """A tap on a remote during a game: `pot`, `foul` or `swap` (see migrations/0002-taps-and-shots.sql)."""

    id: int
    game_id: int
    action: str
    player: int
    made_at: float
    points: int = 0
    ball: str | None = None
    foul_kind: str | None = None
    undone_at: float | None = None


@dataclass(frozen=True)
class RackEvent:
    id: int
    player: int
    action: str
    detail: dict
    undone: bool = False


def clean_name(name: str) -> str:
    """A player's name as it is saved: inner runs of spaces made single, trimmed. Raises ValueError if empty
    or too long."""
    name = " ".join(name.split())
    if not name:
        raise ValueError("Type a name.")
    if len(name) > NAME_LONGEST:
        raise ValueError(f"Names can be at most {NAME_LONGEST} characters.")
    return name


def migrations(folder: Path = MIGRATIONS) -> list[Path]:
    """The migration scripts in order. Each is named NNNN-what.sql, numbered from 0001 without gaps."""
    scripts = sorted(folder.glob("[0-9][0-9][0-9][0-9]-*.sql"))
    for number, script in enumerate(scripts, start=1):
        if int(script.name[:4]) != number:
            raise RuntimeError(f"migration {script.name} should be number {number:04d}")
    return scripts


class Store:
    """The app's one database connection. Safe to use from several threads: calls take turns."""

    def __init__(self, path: Path | str, migrations_folder: Path = MIGRATIONS):
        path = Path(path)
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        # isolation_level=None: we open transactions ourselves, so a command is all or nothing.
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._migrate(migrations(migrations_folder))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    @property
    def version(self) -> int:
        """How many migrations have been applied."""
        return self._db.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self, scripts: list[Path]) -> None:
        with self._lock:
            done = self.version
            if done > len(scripts):
                raise RuntimeError(f"the database has {done} migrations, this app knows only {len(scripts)}")
            for number, script in enumerate(scripts[done:], start=done + 1):
                # One script and its version number in one transaction: a failed script leaves no trace.
                sql = script.read_text(encoding="utf-8")
                try:
                    self._db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
                except sqlite3.Error as error:
                    if self._db.in_transaction:
                        self._db.execute("ROLLBACK")
                    raise RuntimeError(f"migration {script.name} failed: {error}") from error

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Everything inside is saved together, or not at all if it raises."""
        with self._lock:
            if self._db.in_transaction:  # nested: the outer one decides
                yield
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    # --- commands

    def command_answer(self, command_id: str) -> dict | None:
        """The answer saved for a command id, or None if this id is new."""
        row = self._one("SELECT answer FROM commands WHERE id = ?", (command_id,))
        return None if row is None else json.loads(row["answer"])

    def save_command(self, command_id: str, action: str, answer: dict, now: float) -> None:
        self._run(
            "INSERT INTO commands (id, action, answer, received_at) VALUES (?, ?, ?, ?)",
            (command_id, action, json.dumps(answer), now),
        )

    # --- settings

    def setting(self, name: str, default: str | None = None) -> str | None:
        """A saved setting, or `default` if it was never set."""
        row = self._one("SELECT value FROM settings WHERE name = ?", (name,))
        return default if row is None else row["value"]

    def set_setting(self, name: str, value: str) -> None:
        self._run(
            "INSERT INTO settings (name, value) VALUES (?, ?)"
            " ON CONFLICT (name) DO UPDATE SET value = excluded.value",
            (name, value),
        )

    # --- players

    def players(self) -> list[Player]:
        """Everyone, by name."""
        rows = self._all("SELECT id, name FROM players")
        return sorted((Player(r["id"], r["name"]) for r in rows), key=lambda p: p.name.casefold())

    def player(self, player_id: int) -> Player | None:
        row = self._one("SELECT id, name FROM players WHERE id = ?", (player_id,))
        return None if row is None else Player(row["id"], row["name"])

    def find_player(self, name: str) -> Player | None:
        """The player with this name, ignoring case and extra spaces (`é` and `e` are different names)."""
        name = " ".join(name.split())
        for player in self.players():  # casefold also covers non-ASCII, unlike SQLite's NOCASE
            if player.name.casefold() == name.casefold():
                return player
        return None

    def add_player(self, name: str, now: float) -> Player:
        """A new player. Raises ValueError for a bad name or one that is taken."""
        name = clean_name(name)
        taken = self.find_player(name)
        if taken is not None:
            raise ValueError(f"{taken.name} is already a player.")
        cursor = self._run("INSERT INTO players (name, created_at) VALUES (?, ?)", (name, now))
        return Player(cursor.lastrowid, name)

    # --- games

    @staticmethod
    def _game(row: sqlite3.Row) -> Game:
        return Game(
            row["id"], row["kind"], row["player1_id"], row["player2_id"], row["breaker_id"],
            row["started_at"], row["ended_at"], row["winner_id"],
            row["rulebook"] if "rulebook" in row.keys() else None,
            bool(row["result_only"]) if "result_only" in row.keys() else False,
        )  # fmt: skip

    def start_game(
        self,
        kind: str,
        player1: int,
        player2: int,
        breaker: int,
        now: float,
        *,
        rulebook: str | None = None,
        result_only: bool = False,
    ) -> Game:
        if kind not in GAME_KINDS:  # the database keeps any kind (0004); the kinds are in game_kinds.py
            raise ValueError(f"Unknown kind of game: {kind}")
        if result_only:
            cursor = self._run(
                "INSERT INTO games (kind, player1_id, player2_id, breaker_id, started_at, rulebook, "
                "result_only) "
                "VALUES (?, ?, ?, ?, ?, ?, 1)",
                (kind, player1, player2, breaker, now, rulebook),
            )
        elif rulebook is None:  # also used by migration tests opening a database from before rulebooks
            cursor = self._run(
                "INSERT INTO games (kind, player1_id, player2_id, breaker_id, started_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (kind, player1, player2, breaker, now),
            )
        else:
            cursor = self._run(
                "INSERT INTO games (kind, player1_id, player2_id, breaker_id, started_at, rulebook) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (kind, player1, player2, breaker, now, rulebook),
            )
        return Game(
            cursor.lastrowid, kind, player1, player2, breaker, now, rulebook=rulebook, result_only=result_only
        )

    def end_game(self, game_id: int, winner: int | None, now: float) -> Game:
        self._run("UPDATE games SET ended_at = ?, winner_id = ? WHERE id = ?", (now, winner, game_id))
        game = self.game(game_id)
        assert game is not None
        return game

    def game(self, game_id: int) -> Game | None:
        row = self._one("SELECT * FROM games WHERE id = ?", (game_id,))
        return None if row is None else self._game(row)

    def current_game(self) -> Game | None:
        """The game being played (not ended yet), if any."""
        row = self._one("SELECT * FROM games WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1")
        return None if row is None else self._game(row)

    def last_game(self) -> Game | None:
        """The game that ended last, with or without a result."""
        row = self._one(
            "SELECT * FROM games WHERE ended_at IS NOT NULL ORDER BY ended_at DESC, id DESC LIMIT 1"
        )
        return None if row is None else self._game(row)

    def rack_events(self, game_id: int) -> list[RackEvent]:
        rows = self._all("SELECT * FROM rack_events WHERE game_id = ? ORDER BY id", (game_id,))
        return [
            RackEvent(
                row["id"], row["player_id"], row["action"], json.loads(row["detail"]), bool(row["undone"])
            )
            for row in rows
        ]

    def add_rack_event(self, game_id: int, player: int, action: str, detail: dict) -> None:
        self._run(
            "INSERT INTO rack_events (game_id, player_id, action, detail) VALUES (?, ?, ?, ?)",
            (game_id, player, action, json.dumps(detail)),
        )

    def undo_rack_event(self, game_id: int, event_id: int) -> None:
        self._run("UPDATE rack_events SET undone = 1 WHERE game_id = ? AND id = ?", (game_id, event_id))

    # --- taps and shots

    @staticmethod
    def _tap(row: sqlite3.Row) -> Tap:
        return Tap(
            row["id"], row["game_id"], row["action"], row["player_id"], row["made_at"], row["points"],
            row["ball"], row["foul_kind"], row["undone_at"],
        )  # fmt: skip

    def add_tap(
        self,
        game_id: int,
        action: str,
        player: int,
        now: float,
        points: int = 0,
        ball: str | None = None,
        foul_kind: str | None = None,
    ) -> Tap:
        cursor = self._run(
            "INSERT INTO taps (game_id, action, player_id, points, ball, foul_kind, made_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (game_id, action, player, points, ball, foul_kind, now),
        )
        return Tap(cursor.lastrowid, game_id, action, player, now, points, ball, foul_kind)

    def tap(self, tap_id: int) -> Tap | None:
        row = self._one("SELECT * FROM taps WHERE id = ?", (tap_id,))
        return None if row is None else self._tap(row)

    def taps(self, game_id: int) -> list[Tap]:
        """The game's taps that were not taken back, oldest first."""
        rows = self._all(
            "SELECT * FROM taps WHERE game_id = ? AND undone_at IS NULL ORDER BY made_at, id", (game_id,)
        )
        return [self._tap(r) for r in rows]

    def set_foul(self, tap_id: int, foul_kind: str | None, points: int) -> None:
        """Give a foul its kind and (in snooker) its penalty."""
        self._run("UPDATE taps SET foul_kind = ?, points = ? WHERE id = ?", (foul_kind, points, tap_id))

    def undo_tap(self, tap_id: int, now: float) -> None:
        self._run("UPDATE taps SET undone_at = ? WHERE id = ? AND undone_at IS NULL", (now, tap_id))

    def add_shot(
        self, game_id: int, started_at: float, ended_at: float, replay_key: str | None = None
    ) -> None:
        if replay_key is None:  # also used by migration tests creating pre-rules data
            self._run(
                "INSERT INTO shots (game_id, started_at, ended_at) VALUES (?, ?, ?)",
                (game_id, started_at, ended_at),
            )
        else:
            self._run(
                "INSERT INTO shots (game_id, started_at, ended_at, replay_key) VALUES (?, ?, ?, ?)",
                (game_id, started_at, ended_at, replay_key),
            )

    def shot_replays(self, game_id: int) -> dict[str, float]:
        """The game's detections with their replay keys and shot start times, oldest first."""
        return {
            row["replay_key"]: row["started_at"]
            for row in self._all(
                "SELECT replay_key, started_at FROM shots WHERE game_id = ? AND replay_key IS NOT NULL"
                " ORDER BY started_at, id",
                (game_id,),
            )
        }

    def shot_starts(self, game_id: int) -> list[float]:
        """When each of the game's shots started, in order."""
        rows = self._all("SELECT started_at FROM shots WHERE game_id = ? ORDER BY started_at", (game_id,))
        return [r["started_at"] for r in rows]

    def wins(
        self,
        a: int,
        b: int,
        kind: str | None = None,
        since: float | None = None,
        *,
        confirmed: bool | None = None,
    ) -> tuple[int, int]:
        """Games won between two players, optionally filtered by kind, date, and confirmed-shot scoring."""
        sql = (
            "SELECT winner_id, COUNT(*) AS n FROM games WHERE winner_id IS NOT NULL"
            " AND ((player1_id = ? AND player2_id = ?) OR (player1_id = ? AND player2_id = ?))"
        )
        args: list = [a, b, b, a]
        if kind is not None:
            sql += " AND kind = ?"
            args.append(kind)
        if since is not None:
            sql += " AND ended_at >= ?"
            args.append(since)
        if confirmed is not None:
            sql += " AND (rulebook IS NOT NULL) = ?"
            args.append(confirmed)
        counts = {r["winner_id"]: r["n"] for r in self._all(sql + " GROUP BY winner_id", tuple(args))}
        return counts.get(a, 0), counts.get(b, 0)
