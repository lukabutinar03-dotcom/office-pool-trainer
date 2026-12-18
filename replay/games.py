"""What the table is doing: nobody playing, setting up a game, or a game being played (decision record 0002).

One state on the server, two kinds of view: the table screen and any number of phone remotes. Remotes send
commands; `Table.command` handles one at a time and saves each command's changes, with its id, in one
database transaction (`store.py`).

Several phones, one game (0002 point 4):

- The state has a `version` that goes up with every change. Every view shows the version it was drawn from.
- Every command has an `id`, made by the phone when the button is pressed and sent again unchanged on a retry.
  A command id that was seen before changes nothing and gets the first answer again.
- Commands that act on what the player saw (`VERSIONED`) also carry the version the phone was showing, and are
  refused as a conflict if the state has moved on since. Of two phones tapping *End game* at once, only the
  first ends the game; the other phone redraws and sees the result.

States:

- `idle`: nobody playing. The screen shows the live table and the QR code, and for `GAME_OVER_SECONDS` after
  a game the result. *Start game* opens the set-up; *Rematch* starts the last game's players again (0003
  point 5).
- `setup`: the kind of game, the two players and who breaks, chosen on a remote and shown on the screen.
- `playing`: a game is on. Detected shots are saved. In manually scored games the remote records scoring
  actions, and the app works out the score and whose turn it is. The remote can save the winner or end a
  game without a result.

*Potted* and *Foul* name the game they were sent from, so two people scoring at once both count and a late
tap cannot land in a rematch. *Undo* and the foul's
second tap name the tap they act on, so they never touch a newer tap the player didn't see, and undoing a tap
twice does nothing the second time; they are not checked against the version either, because every detected
shot moves the version on. *Swap turn* is checked against it: it acts on whose turn the phone showed.
*Replay last shot* and *Skip* work in every state and are not checked against the version.

WPA pool scores use confirmed rack events in `eight_ball.py` and `nine_ball.py`. Confirmations and
corrections carry the game ID and rack revision. Camera replays can arrive independently, and a stale
phone cannot score the next shot. The rack result can be corrected until the scorekeeper saves it.

*Sound* (`{"on": true}` or `false`) also works in every state: it switches the table screen's sound effects
on or off for every screen (0003 point 8). It is off until someone turns it on, and is saved, so it stays
as it is after a restart. It names the value it wants rather than flipping it, so it needs no version either.
Nor does it move the version on, so a tap sent from another phone at the same moment is never refused because
of it; views count settings changes apart, in `settings`.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Protocol

import eight_ball
import nine_ball
from game_kinds import GAME_KINDS, KINDS, GameKind, game_kind
from score import FOUL_KINDS, Score, score
from shots import Shot
from store import Game, Store, Tap
from tournament import advance, draw

log = logging.getLogger(__name__)

GAME_OVER_SECONDS = 20.0
VERSIONED = frozenset({"new_game", "kind", "pick", "breaker", "start", "cancel", "end", "rematch", "swap"})
TOURNAMENT_ACTIONS = frozenset({"draw_tournament", "start_tournament", "start_match", "clear_tournament"})
VERSIONED |= TOURNAMENT_ACTIONS
RACK_ACTIONS = frozenset({"rack_shot", "rack_choice", "rack_undo", "rack_stalemate"})
SCORING = frozenset({"pot", "foul", "foul_detail", "undo", "swap"}) | RACK_ACTIONS
ACTIONS = VERSIONED | SCORING | {
    "add_player", "add_tournament_player", "replay", "skip", "sound", "rack", "rack_replay"
}  # fmt: skip
NINE_BALL_RULINGS = ("shot", "push_out", "take", "hand_back", "warn", "undo")
REFUSED_IN = {"idle": "No game is on.", "setup": "A game is being set up.", "playing": "A game is on."}


class ShotControl(Protocol):
    """What the remote's *Replay last shot* and *Skip* need, and where detected shots come from (see
    shot_replay.ShotReplay)."""

    def replay_last(self) -> bool: ...

    def replay_by_key(self, key: str) -> bool: ...

    def skip(self) -> bool: ...

    def add_listener(self, listener: Callable[[Shot, float], None]) -> None: ...


class Refused(Exception):
    """A command that can't be done in this state; the message is shown on the remote."""


class RackConflict(Exception):
    """Another phone changed the confirmed rack since this phone saw it."""


@dataclass(frozen=True)
class Setup:
    """A game being set up: its kind, the players picked so far (in the order picked), and who breaks."""

    kind: str = KINDS[0]
    picked: tuple[int, ...] = ()
    breaker: int | None = None
    rulebook: str | None = None
    result_only: bool = False


@dataclass
class _State:
    name: str = "idle"
    setup: Setup | None = None
    game: Game | None = None
    extra: dict = field(default_factory=dict)


def start_of_day(now: float) -> float:
    """Local midnight before `now`, for today's tally."""
    return datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class Table:
    """The state machine. Thread-safe: commands take turns."""

    def __init__(
        self,
        store: Store,
        shots: ShotControl | None = None,
        clock: Callable[[], float] = time.time,
        default_kind: str = KINDS[0],
        snooker_shots: ShotControl | None = None,
    ):
        if default_kind not in GAME_KINDS:
            raise ValueError(f"unknown kind of game {default_kind!r}, not one of {', '.join(GAME_KINDS)}")
        self._default_kind = default_kind  # before the first game
        self._store = store
        self._shots = shots
        self._snooker_shots = snooker_shots
        self._clock = clock
        self._lock = threading.Lock()
        # Starts from the time in milliseconds, so a version from before a restart is never mistaken for a
        # current one.
        self._version = int(clock() * 1000)
        # Counts changes to settings (the sound switch). They are not part of `version`, so switching the
        # sound never makes another phone's tap a conflict, but a remote waiting for a change still sees them.
        self._settings = 0
        self._state = _State()
        last = store.last_game()
        self._last_kind = last.kind if last is not None else default_kind
        game = store.current_game()  # a game survives a restart (a deploy)
        if game is not None:
            self._state = _State("playing", game=game)
        if shots is not None:
            shots.add_listener(self.shot_detected)
        if snooker_shots is not None:
            snooker_shots.add_listener(lambda shot, now: self.shot_detected(shot, now, snooker=True))

    @property
    def version(self) -> int:
        return self._version

    @property
    def settings(self) -> int:
        return self._settings

    @property
    def state(self) -> str:
        return self._state.name

    def kind(self) -> str:
        """The kind of game on the table: the one being played or set up, else the last one played, else the
        default (`default_kind`). The virtual table expects its balls."""
        with self._lock:
            return self._kind()

    def _kind(self) -> str:
        s = self._state
        game = s.game or s.setup
        if game is not None:
            return game.kind
        return self._last_kind if self._last_kind in GAME_KINDS else self._default_kind

    def _shot_control(self) -> ShotControl | None:
        if self._snooker_shots is not None and self._kind() == "snooker":
            return self._snooker_shots
        return self._shots

    # --- commands

    def command(self, command: dict) -> dict:
        """Handle one remote command: `{"id": ..., "action": ..., "version": ..., ...}`.

        Answers `{"ok": True}`, `{"ok": False, "conflict": True}` (sent from an out-of-date view) or
        `{"ok": False, "error": "..."}`, plus `"repeat": True` when this command id was handled before.
        Raises ValueError for a command that is malformed (no id, unknown action).
        """
        command_id = command.get("id")
        if not isinstance(command_id, str) or not 8 <= len(command_id) <= 64:
            raise ValueError("a command needs an id of 8 to 64 characters")
        action = command.get("action")
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        with self._lock:
            saved = self._store.command_answer(command_id)
            if saved is not None:
                return {**saved, "repeat": True}
            now = self._clock()
            before = self._state
            previous_shots = self._shot_control()
            changed = False
            setting = False
            try:
                with self._store.transaction():
                    if action in VERSIONED and command.get("version") != self._version:
                        answer: dict = {"ok": False, "conflict": True}
                    else:
                        try:
                            if action == "sound":
                                setting = self._switch_sound(command)
                            else:
                                changed = self._apply(action, command, now)
                            answer = {"ok": True}
                        except Refused as refused:
                            answer = {"ok": False, "error": str(refused)}
                        except RackConflict:
                            answer = {"ok": False, "conflict": True}
                    self._store.save_command(command_id, action, answer, now)
            except BaseException:
                self._state = before  # nothing was saved, so nothing happened
                raise
            if changed:
                if before.game is not None and self._state.name == "idle":
                    self._last_kind = before.game.kind
                if previous_shots is not None and previous_shots is not self._shot_control():
                    previous_shots.skip()
                self._version += 1
            if setting:
                self._settings += 1
            if not answer["ok"]:
                log.info("remote %s: %s", action, answer.get("error", "conflict"))
            return answer

    def _apply(self, action: str, c: dict, now: float) -> bool:
        """Do one command. Returns whether the state changed. Raises Refused before writing anything."""
        s = self._state
        if action in TOURNAMENT_ACTIONS:
            return self._tournament_command(action, c, now)
        if action == "replay":
            shots = self._shot_control()
            if shots is None or not shots.replay_last():
                raise Refused("No shot to replay yet.")
            return False
        if action == "skip":
            if (shots := self._shot_control()) is not None:
                shots.skip()
            return False
        if action in ("new_game", "rematch"):
            self._need("idle")
            if action == "new_game":
                last = self._store.last_game()
                known = last is not None and last.kind in GAME_KINDS  # not one renamed or removed since
                result_only = self._result_only(c)
                kind = last.kind if known else self._default_kind
                rulebook = (
                    game_kind(kind).rules_edition if known and last.rulebook and not result_only else None
                )
                setup = Setup(kind=kind, rulebook=rulebook, result_only=result_only)
                self._state = _State("setup", setup=setup)
                return True
            last = self._store.last_game()
            if last is None:
                raise Refused("No game to play again yet.")
            if self._was_tournament_game(last):
                raise Refused("Start pending matches from the tournament bracket.")
            if last.kind not in GAME_KINDS:
                raise Refused(f"{last.kind} isn't played here any more. Start a new game.")
            breaker = self._player_in(c.get("breaker"), last.players)
            rulebook = game_kind(last.kind).rules_edition if last.rulebook else None
            self._state = _State(
                "playing",
                game=self._store.start_game(
                    last.kind, *last.players, breaker, now, rulebook=rulebook, result_only=last.result_only
                ),
            )
            log.info("game %d: rematch", self._state.game.id)
            return True

        if action in SCORING:
            self._need("playing")
            if s.game.result_only:
                raise Refused("This game records the winner only.")
            if s.game.rack_engine == "nine_ball":
                raise Refused("Use the rack's confirmed shot controls.")
            return self._score_command(action, c, now)

        if action == "rack_replay":
            self._need("playing")
            return self._rack_replay(s.game, c)
        if action == "rack":
            self._need("playing")
            return self._nine_ball_command(s.game, c, now)

        if action == "end":
            self._need("playing")
            game = s.game
            if game.rack_engine == "nine_ball":
                raise Refused("Use the rack's result controls.")
            winner = c.get("winner")
            if winner is not None:
                winner = self._player_in(winner, game.players)
            if game.rack_engine == "eight_ball" and winner != self._eight_ball_rack(game).winner:
                raise Refused("Record and confirm the rack's result first.")
            return self._end_game(game, winner, now)

        if action in ("add_player", "add_tournament_player"):
            if action == "add_tournament_player":
                self._need("idle")
                tournament = self._tournament()
                if tournament and tournament["winner"] is None:
                    raise Refused("Finish or cancel the current tournament first.")
            else:
                self._need("setup")
            name = c.get("name")
            if not isinstance(name, str):
                raise Refused("Type a name.")
            try:
                player = self._store.add_player(name, now)
            except ValueError as error:
                raise Refused(str(error)) from None
            if s.setup is not None and len(s.setup.picked) < 2:
                self._state = replace(s, setup=self._toggle(s.setup, player.id))
            return True

        # The rest happen while setting up a game.
        self._need("setup")
        setup = s.setup
        if action == "cancel":
            self._state = _State("idle")
        elif action == "kind":
            kind = c.get("kind")
            if not isinstance(kind, str) or kind not in GAME_KINDS:
                raise Refused("Unknown game.")
            rulebook = self._rulebook(kind, c.get("rulebook"))
            result_only = self._result_only(c, rulebook)
            self._state = replace(
                s, setup=replace(setup, kind=kind, rulebook=rulebook, result_only=result_only)
            )
        elif action == "pick":
            player = self._existing_player(c.get("player"))
            self._state = replace(s, setup=self._toggle(setup, player))
        elif action == "breaker":
            breaker = self._player_in(c.get("player"), setup.picked)
            self._state = replace(s, setup=replace(setup, breaker=breaker))
        elif action == "start":
            if len(setup.picked) != 2 or setup.breaker is None:
                raise Refused("Pick two players first.")
            rulebook = self._rulebook(setup.kind, setup.rulebook)
            game = self._store.start_game(
                setup.kind,
                *setup.picked,
                setup.breaker,
                now,
                rulebook=rulebook,
                result_only=setup.result_only,
            )
            self._state = _State("playing", game=game)
            log.info("game %d started: %s", game.id, setup.kind)
        return True

    def _end_game(self, game: Game, winner: int | None, now: float) -> bool:
        self._store.end_game(game.id, winner, now)
        tournament = self._tournament()
        if tournament and advance(tournament, game.id, winner):
            self._save_tournament(tournament)
            self._store.set_setting("last_tournament_game", str(game.id))
        self._state = _State("idle")
        log.info("game %d ended, winner %s", game.id, winner)
        return True

    def _rack_replay(self, game: Game, c: dict) -> bool:
        if game.rack_engine is None or type(c.get("game")) is not int or c["game"] != game.id:
            raise Refused("That replay is not from this rack.")
        key = c.get("replay")
        detections = self._store.shot_replays(game.id)
        if not isinstance(key, str) or key not in detections:
            raise Refused("That replay is not from this rack.")
        if game.rack_engine == "eight_ball" and detections[key] < self._eight_ball_rack(game).started_at:
            raise Refused("That replay is not from this rack.")
        shots = self._shot_control()
        if shots is None or not shots.replay_by_key(key):
            raise Refused("The footage for that shot is unavailable.")
        return False

    def _nine_ball_command(self, game: Game, c: dict, now: float) -> bool:
        if game.rack_engine != "nine_ball":
            raise Refused("This game does not use 9-ball rulings.")
        if type(c.get("game")) is not int or c["game"] != game.id:
            raise Refused("That ruling was for a different rack.")
        detections = self._store.shot_replays(game.id)
        rack = nine_ball.Rack(game, self._store.rack_events(game.id))
        # A camera detection may update the table view while someone fills out a shot result.
        if c.get("revision") != rack.revision:
            raise Refused("Another remote changed the rack. Review the current ruling.")
        ruling = c.get("ruling")
        if ruling == "save":
            if rack.winner is None:
                raise Refused("The rack has no winner yet.")
            return self._end_game(game, rack.winner, now)
        if ruling in ("abandon", "concede"):
            if rack.winner is not None:
                raise Refused("Save the rack result or undo the last shot.")
            winner = (
                game.opponent(self._player_in(c.get("player"), game.players)) if ruling == "concede" else None
            )
            return self._end_game(game, winner, now)
        if ruling not in NINE_BALL_RULINGS:
            raise Refused("Unknown rack action.")
        try:
            detail = rack.validate(ruling, c, detections)
        except nine_ball.InvalidRackAction as error:
            raise Refused(str(error)) from None
        if ruling == "undo":
            self._store.undo_rack_event(game.id, detail["event"])
        else:
            self._store.add_rack_event(game.id, rack.turn, ruling, detail)
        return True

    def _tournament(self) -> dict | None:
        return json.loads(self._store.setting("tournament", "null"))

    def _was_tournament_game(self, game: Game) -> bool:
        return self._store.setting("last_tournament_game") == str(game.id)

    def _save_tournament(self, tournament: dict | None) -> None:
        self._store.set_setting("tournament", json.dumps(tournament))

    def _tournament_command(self, action: str, command: dict, now: float) -> bool:
        self._need("idle")
        tournament = self._tournament()
        if action in ("draw_tournament", "start_tournament"):
            if tournament and tournament["winner"] is None:
                raise Refused("Finish or cancel the current tournament first.")
            entrants = command.get("players")
            if not isinstance(entrants, list) or not 2 <= len(entrants) <= 16:
                raise Refused("Pick 2 to 16 players.")
            players = [self._existing_player(player) for player in entrants]
            if len(set(players)) != len(players):
                raise Refused("Pick each player once.")
            kind = command.get("kind")
            if not isinstance(kind, str) or kind not in GAME_KINDS:
                raise Refused("Unknown game.")
            rulebook = self._rulebook(kind, command.get("rulebook"))
            bracket = draw(kind, players)
            if rulebook:
                bracket["rulebook"] = rulebook
            if self._result_only(command, rulebook):
                bracket["result_only"] = True
            if action == "start_tournament":
                opening = bracket["rounds"][0][0]  # The draw puts playable matches before any byes.
                self._start_tournament_match(bracket, opening, opening["players"][0], now)
            self._save_tournament(bracket)
        elif action == "clear_tournament":
            self._save_tournament(None)
        else:
            if not tournament or tournament["winner"] is not None:
                raise Refused("No tournament match is ready.")
            matches = tournament["rounds"][-1]
            index = command.get("match")
            if type(index) is not int or not 0 <= index < len(matches):
                raise Refused("Unknown match.")
            match = matches[index]
            if match["winner"] is not None or match["game"] is not None:
                raise Refused("This match is already decided or in progress.")
            self._start_tournament_match(tournament, match, command.get("breaker"), now)
            self._save_tournament(tournament)
        return True

    def _start_tournament_match(self, tournament: dict, match: dict, breaker: object, now: float) -> None:
        first, second = match["players"]
        breaker = self._player_in(breaker, (first, second))
        kind = tournament["kind"]
        rulebook = self._rulebook(kind, tournament.get("rulebook"))
        result_only = tournament.get("result_only", False)
        game = self._store.start_game(
            kind, first, second, breaker, now, rulebook=rulebook, result_only=result_only
        )
        match["game"] = game.id
        self._state = _State("playing", game=game)

    def _score_command(self, action: str, c: dict, now: float) -> bool:
        g = self._state.game
        if action in RACK_ACTIONS:
            return self._eight_ball_command(g, action, c, now)
        if g.rulebook:
            raise Refused("Use the confirmed shot controls for WPA 8-ball.")
        if action in ("pot", "foul"):
            game_id = c.get("game")
            if type(game_id) is not int or game_id != g.id:
                raise Refused("That score was for a different game. Try again.")
        rules = game_kind(g.kind)
        if action == "pot":
            player = self._player_in(c.get("player"), g.players)
            if not rules.pot_balls:  # every pot is one ball (pool)
                self._store.add_tap(g.id, "pot", player, now, points=1)
                return True
            ball = rules.pot_ball(c.get("ball"))
            if ball is None:
                raise Refused("Which ball?")
            self._store.add_tap(g.id, "pot", player, now, points=ball.points, ball=ball.name)
        elif action == "foul":
            player = self._player_in(c.get("player"), g.players)
            kind = self._foul_kind(c.get("kind"))
            penalty = self._penalty(rules, c.get("penalty", rules.penalties[0])) if rules.penalties else 0
            self._store.add_tap(g.id, "foul", player, now, points=penalty, foul_kind=kind)
        elif action == "foul_detail":
            tap = self._tap_in(g, c.get("tap"))
            if tap.action != "foul":
                raise Refused("That tap wasn't a foul.")
            if tap.undone_at is not None:
                raise Refused("That foul was taken back.")
            kind = self._foul_kind(c["kind"]) if "kind" in c else tap.foul_kind
            penalty = self._penalty(rules, c["penalty"]) if rules.penalties and "penalty" in c else tap.points
            if (kind, penalty) == (tap.foul_kind, tap.points):
                return False
            self._store.set_foul(tap.id, kind, penalty)
        elif action == "undo":
            tap = self._tap_in(g, c.get("tap"))
            if tap.undone_at is not None:
                return False  # taken back already, maybe from another phone: nothing more to do
            self._store.undo_tap(tap.id, now)
        else:  # swap
            self._store.add_tap(g.id, "swap", g.opponent(self._score(g).turn), now)
        return True

    @staticmethod
    def _rulebook(kind: str, edition: object) -> str | None:
        if edition is None:
            return None
        if edition == game_kind(kind).rules_edition:
            return edition
        raise Refused("Unknown rulebook for this game.")

    @staticmethod
    def _result_only(command: dict, rulebook: str | None = None) -> bool:
        value = command.get("result_only", False)
        if type(value) is not bool or (value and rulebook):
            raise Refused("Choose result only or manual scoring.")
        return value

    def _eight_ball_rack(self, game: Game) -> eight_ball.Rack:
        return eight_ball.play(game, self._store.rack_events(game.id))

    def _eight_ball_command(self, game: Game, action: str, c: dict, now: float) -> bool:
        if type(c.get("game")) is not int or c["game"] != game.id:
            raise Refused("That score was for a different game. Try again.")
        if game.rack_engine != "eight_ball":
            raise Refused("This game does not use 8-ball rulings.")
        rack = self._eight_ball_rack(game)
        if c.get("revision") != rack.revision:
            raise RackConflict
        if action == "rack_undo":
            if rack.last is None:
                return False
            self._store.undo_rack_event(game.id, rack.last.id)
            return True
        if action == "rack_shot":
            if type(c.get("player")) is not int or c["player"] != rack.turn:
                raise Refused("Confirm the shot for the player at the table.")
            try:
                detail = rack.shot(c)
            except ValueError as error:
                raise Refused(str(error)) from None
            event = "shot"
        elif action == "rack_choice":
            choice = c.get("choice")
            if choice not in rack.choices:
                raise Refused("Choose one of the available break options.")
            event, detail = "choice", {"choice": choice}
            if choice in ("rebreak", "other_rebreak"):
                detail["started_at"] = now
        else:
            if rack.breaking or rack.winner is not None or rack.choices:
                raise Refused("Only a rack in play can be declared a stalemate.")
            event, detail = "stalemate", {"started_at": now}
        self._store.add_rack_event(game.id, rack.turn, event, detail)
        return True

    @staticmethod
    def _foul_kind(kind: object) -> str | None:
        if kind is not None and kind not in FOUL_KINDS:
            raise Refused("Unknown kind of foul.")
        return kind  # type: ignore[return-value]

    @staticmethod
    def _penalty(rules: GameKind, penalty: object) -> int:
        if type(penalty) is not int or penalty not in rules.penalties:
            # The values allowed, not a range: (2, 5) has no 3.
            *most, last = (str(p) for p in rules.penalties)
            allowed = f"{', '.join(most)} or {last}" if most else last
            raise Refused(f"A foul gives {allowed} points.")
        return penalty

    def _tap_in(self, game: Game, tap_id: object) -> Tap:
        tap = self._store.tap(tap_id) if type(tap_id) is int else None
        if tap is None or tap.game_id != game.id:
            raise Refused("That tap isn't in this game.")
        return tap

    def _score(self, game: Game) -> Score:
        return score(game, self._store.shot_starts(game.id), self._store.taps(game.id))

    # --- shots

    def shot_detected(self, shot: Shot, now: float, *, snooker: bool = False) -> None:
        """A shot has ended (from the shot detector, on its reader thread). `shot` and `now` are on the
        detector's clock; the shot is saved on this one. Counts only while a game is on."""
        with self._lock:
            game = self._state.game
            if self._state.name != "playing" or game is None:
                return
            if self._snooker_shots is not None and snooker != (game.kind == "snooker"):
                return
            wall = self._clock()
            start, end = wall - (now - shot.start), wall - (now - shot.end)
            ruled = game.rack_engine is not None
            if end < game.started_at or ((ruled or game.result_only) and start < game.started_at):
                return
            with self._store.transaction():
                self._store.add_shot(
                    game.id, max(start, game.started_at), end, shot.replay_key if ruled else None
                )
            self._version += 1

    def _switch_sound(self, c: dict) -> bool:
        """The sound switch. Returns whether it changed. Raises Refused before writing anything."""
        on = c.get("on")
        if type(on) is not bool:
            raise Refused("Sound on or off?")
        if on == self._sound():
            return False
        self._store.set_setting("sound", "on" if on else "off")
        log.info("sound %s", "on" if on else "off")
        return True

    def _sound(self) -> bool:
        return self._store.setting("sound", "off") == "on"

    def _need(self, state: str) -> None:
        now = self._state.name
        if now != state:
            raise Refused(REFUSED_IN[now])

    def _existing_player(self, player: object) -> int:
        if type(player) is not int or self._store.player(player) is None:
            raise Refused("Unknown player.")
        return player

    @staticmethod
    def _player_in(player: object, players: tuple[int, ...]) -> int:
        if type(player) is not int or player not in players:
            raise Refused("That player isn't in this game.")
        return player  # type: ignore[return-value]

    @staticmethod
    def _toggle(setup: Setup, player: int) -> Setup:
        """Pick a player, or unpick one already picked. The first player picked breaks unless changed."""
        if player in setup.picked:
            picked = tuple(p for p in setup.picked if p != player)
        elif len(setup.picked) >= 2:
            raise Refused("Two players already. Tap one to take them out first.")
        else:
            picked = (*setup.picked, player)
        breaker = setup.breaker if setup.breaker in picked else (picked[0] if len(picked) == 2 else None)
        return replace(setup, picked=picked, breaker=breaker)

    # --- what the screen and the remotes show

    def view(self) -> dict:
        """Everything the screen and the remotes draw from, with the version it belongs to."""
        with self._lock:
            now = self._clock()
            s = self._state
            players = self._store.players()
            names = {p.id: p.name for p in players}
            view: dict = {
                "version": self._version,
                "settings": self._settings,
                "state": s.name,
                "kinds": list(GAME_KINDS),
                "rulebooks": {
                    name: kind.rules_edition for name, kind in GAME_KINDS.items() if kind.rules_edition
                },
                # How each kind is scored (game_kinds.py): the remote's buttons, the screen's wording.
                "rules": {name: kind.rules() for name, kind in GAME_KINDS.items()},
                "players": [{"id": p.id, "name": p.name} for p in players],
                "kind": self._kind(),
                "setup": None,
                "game": None,
                "last": None,
                "game_over": False,
                "sound": self._sound(),
                "tournament": self._tournament(),
            }
            if s.setup is not None:
                setup = s.setup
                view["setup"] = {"kind": setup.kind, "picked": list(setup.picked), "breaker": setup.breaker}
                if setup.rulebook:
                    view["setup"]["rulebook"] = setup.rulebook
                if setup.result_only:
                    view["setup"]["result_only"] = True
            if s.game is not None:
                g = s.game
                view["game"] = {
                    **self._game_view(g, names, now),
                    "breaker": g.breaker,
                    "elapsed": round(max(0.0, now - g.started_at)),
                }
            last = self._store.last_game()
            if last is not None and last.ended_at is not None:
                view["last"] = {
                    **self._game_view(last, names, now),
                    "winner": last.winner,
                    "tournament_match": self._was_tournament_game(last),
                    "duration": round(last.ended_at - last.started_at),
                    "ago": round(max(0.0, now - last.ended_at)),
                    "all_time": list(
                        self._store.wins(
                            last.player1,
                            last.player2,
                            last.kind,
                            confirmed=bool(last.rulebook) if game_kind(last.kind).rules_edition else None,
                        )
                    ),
                }
                view["game_over"] = s.name == "idle" and now - last.ended_at < GAME_OVER_SECONDS
            return view

    def _game_view(self, g: Game, names: dict[int, str], now: float) -> dict:
        return {
            "id": g.id,
            "kind": g.kind,
            **({"rulebook": g.rulebook} if g.rulebook else {}),
            **(
                {"result_only": True, "score": None, "detected_shots": len(self._store.shot_starts(g.id))}
                if g.result_only
                else {"score": self._score_view(g, names)}
            ),
            "players": [{"id": p, "name": names.get(p, "?")} for p in g.players],
            # Today's tally between the two, in the order of `players` (0003 point 5).
            "today": list(
                self._store.wins(
                    g.player1,
                    g.player2,
                    g.kind,
                    since=start_of_day(now),
                    confirmed=bool(g.rulebook) if game_kind(g.kind).rules_edition else None,
                )
            ),
        }

    def _score_view(self, g: Game, names: dict[int, str]) -> dict:
        """The score in the order of the game's players: `score` is balls potted, or points for a kind scored
        in points (snooker)."""
        if g.rack_engine == "nine_ball":
            return self._rack_score_view(g, names)
        rack = self._eight_ball_rack(g) if g.rack_engine == "eight_ball" else None
        if rack is None:
            s = self._score(g)
        else:
            s = Score((rack.sides[g.player1], rack.sides[g.player2]), rack.turn, rack.run, rack.shots, None)
        rules = game_kind(g.kind)
        tap = s.last_tap
        scores = [
            rack.group_score(side.player) if rack else (side.points if rules.points else side.balls)
            for side in s.sides
        ]
        first, second = scores
        leader = None
        if first is not None and second is not None and first != second:
            leader = g.player1 if first > second else g.player2
        return {
            **({"rack": rack.view(self._store.shot_replays(g.id))} if rack is not None else {}),
            "players": [
                {
                    "id": side.player,
                    "score": score,
                    "balls": side.balls,
                    "fouls": side.fouls,
                    "foul_kinds": side.foul_kinds,
                    "best_run": side.best_run,
                }
                for side, score in zip(s.sides, scores, strict=True)
            ],
            "turn": s.turn,
            "run": s.run,
            "shots": s.shots,
            "leader": leader,
            "last_tap": None
            if tap is None
            else {
                "id": tap.id,
                "action": tap.action,
                "player": tap.player,
                "name": names.get(tap.player, "?"),
                "ball": tap.ball,
                "kind": tap.foul_kind,
                "penalty": tap.points if rules.penalties and tap.action == "foul" else None,
            },
        }

    def _rack_score_view(self, game: Game, names: dict[int, str]) -> dict:
        rack = nine_ball.Rack(game, self._store.rack_events(game.id))
        detections = self._store.shot_replays(game.id)
        last = rack.rulings[-1] if rack.rulings else None
        tap = None
        if last and (last.foul or (last.result.pocketed and not last.push_out)):
            tap = {
                "id": last.id,
                "action": "foul" if last.foul else "pot",
                "player": last.shooter,
                "name": names[last.shooter],
                "ball": None if last.foul else str(last.result.pocketed[-1]),
            }
        return {
            "players": [
                {
                    "id": p,
                    "score": side.balls,
                    "balls": side.balls,
                    "fouls": side.fouls,
                    "foul_kinds": side.foul_kinds,
                    "best_run": side.best_run,
                    "consecutive": rack.consecutive[p],
                }
                for p, side in rack.sides.items()
            ],
            "turn": rack.turn if rack.winner is None else None,
            "run": rack.run,
            "shots": len(rack.rulings),
            "leader": rack.winner,
            "last_tap": tap,
            "rack": {
                "edition": game.rulebook,
                "revision": rack.revision,
                "target": rack.target,
                "remaining": sorted(rack.remaining),
                "ball_in_hand": rack.ball_in_hand,
                "push_available": rack.push_available,
                "push_declared": rack.push_declared,
                "push_choice": rack.push_choice,
                "needs_warning": rack.needs_warning,
                "warned": rack.turn in rack.warned,
                "winner": rack.winner,
                "candidates": rack.replay_candidates(detections),
                "last_action": (
                    {"id": rack.actions[-1].id, "action": rack.actions[-1].action} if rack.actions else None
                ),
                "history": [{**asdict(r), "name": names[r.shooter]} for r in rack.rulings],
            },
        }
