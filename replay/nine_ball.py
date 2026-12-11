"""Apply the WPA 9-ball rack rules to scorekeeper-confirmed events."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from score import Side
from store import Game, RackEvent

FOULS = {
    "cue_ball": "Cue-ball scratch or off the table",
    "wrong_ball": "Wrong ball first",
    "no_contact": "No object-ball contact",
    "no_rail": "No rail after contact",
    "bad_break": "Fewer than four object balls reached a rail",
    "placement": "Cue ball placed outside the break area",
    "off_table": "Object ball driven off the table",
    "double_hit": "Double hit",
    "other": "Other foul",
}
CALLED_FOULS = ("cue_ball", "wrong_ball", "no_rail", "placement", "double_hit", "other")


class InvalidRackAction(ValueError):
    """A ruling that cannot be recorded in the current rack state."""


@dataclass(frozen=True)
class ShotResult:
    first: int | None
    pocketed: list[int]
    off_table: list[int]
    rails: int
    foul: str | None
    replay: str | None


@dataclass(frozen=True)
class Ruling:
    id: int
    shooter: int
    text: str
    foul: str | None
    push_out: bool
    spot_nine: bool
    result: ShotResult


class Rack:
    def __init__(self, game: Game, events: list[RackEvent]):
        self.game = game
        self.turn = game.breaker
        self.remaining = set(range(1, 10))
        self.sides = {p: Side(p) for p in game.players}
        self.consecutive = dict.fromkeys(game.players, 0)
        self.warned: set[int] = set()
        self.ball_in_hand: str | None = "head_string"
        self.push_available = False
        self.push_declared = False
        self.push_choice = False
        self.winner: int | None = None
        self.run = 0
        self.rulings: list[Ruling] = []
        self.shot_events: list[RackEvent] = []
        self.revision = events[-1].id if events else 0
        self.actions: list[RackEvent] = []
        for event in events:
            if event.action == "undo":
                self.actions.pop()
            else:
                self.actions.append(event)
        for event in self.actions:
            if event.action == "shot":
                self._apply_shot(event, ShotResult(**event.detail))
            elif event.action == "warn":
                self.warned.add(self.turn)
            elif event.action == "push_out":
                self.push_declared = True
            else:  # take the table after a push-out, or hand it back to the shooter
                if event.action == "hand_back":
                    self.turn = game.opponent(self.turn)
                self.push_choice = False

    @property
    def target(self) -> int | None:
        return min(self.remaining) if self.remaining and self.winner is None else None

    @property
    def needs_warning(self) -> bool:
        return self.consecutive[self.turn] == 2 and self.turn not in self.warned

    def validate(self, action: str, data: dict, replays: dict[str, float]) -> dict:
        """Validate one event before it is added to the rack's history."""
        if action == "undo":
            if not self.actions or self.actions[-1].id != data.get("event"):
                raise InvalidRackAction("That action is no longer the most recent one.")
            return {}
        if self.winner is not None:
            raise InvalidRackAction("The rack is decided. Save the result or undo the last shot.")
        if action in ("take", "hand_back"):
            if not self.push_choice:
                raise InvalidRackAction("There is no push-out decision to make.")
            return {}
        if self.push_choice:
            raise InvalidRackAction("Choose who shoots after the push-out first.")
        if action == "warn":
            if not self.needs_warning:
                raise InvalidRackAction("The shooter is not due a two-foul warning.")
            return {}
        if action == "push_out":
            if not self.push_available or self.push_declared:
                raise InvalidRackAction("A push-out is available only on the shot after a foul-free break.")
            return {}
        return asdict(self._shot(data, replays))

    def _balls(self, data: object) -> list[int]:
        if not isinstance(data, list) or not all(type(n) is int and n in self.remaining for n in data):
            raise InvalidRackAction("Choose object balls that are still on the table.")
        if len(set(data)) != len(data):
            raise InvalidRackAction("Record each ball only once.")
        return sorted(data)

    def _shot(self, data: dict, replays: dict[str, float]) -> ShotResult:
        pocketed = self._balls(data.get("pocketed"))
        off_table = self._balls(data.get("off_table"))
        if set(pocketed).intersection(off_table):
            raise InvalidRackAction("A ball cannot be both pocketed and driven off the table.")
        first = data.get("first")
        if first is not None and (type(first) is not int or first not in self.remaining):
            raise InvalidRackAction("Choose a first contact from the balls on the table.")
        foul = data.get("foul")
        allowed = CALLED_FOULS
        if self.shot_events:
            allowed = tuple(reason for reason in allowed if reason != "placement")
        if self.push_declared:
            allowed = tuple(reason for reason in allowed if reason not in ("wrong_ball", "no_rail"))
        if foul is not None and foul not in allowed:
            raise InvalidRackAction("Choose a foul that applies to this shot.")
        if "first" not in data and not (self.push_declared or foul or off_table):
            raise InvalidRackAction("Record first contact, or choose No contact.")
        rails = data.get("rails", 0)
        if type(rails) is not int or not 0 <= rails <= (1 if self.shot_events else 9):
            raise InvalidRackAction("Record how many balls reached a rail.")
        if (
            "rails" not in data
            and first == self.target
            and not (self.push_declared or pocketed or off_table or foul)
        ):
            raise InvalidRackAction("Confirm whether the shot met the rail requirement.")
        replay = data.get("replay")
        if replay is not None:
            used = [r.result.replay for r in self.rulings if r.result.replay is not None]
            if not isinstance(replay, str) or replay not in replays:
                raise InvalidRackAction("This replay is not from the current rack.")
            if used and replays[replay] <= replays[used[-1]]:
                raise InvalidRackAction("That detection is already scored or precedes a scored detection.")
        return ShotResult(first, pocketed, off_table, rails, foul, replay)

    def _foul(self, result: ShotResult, breaking: bool) -> str | None:
        if result.foul is not None:
            return result.foul
        if result.off_table:
            return "off_table"
        if self.push_declared:
            return None
        if result.first is None:
            return "no_contact"
        if result.first != self.target:
            return "wrong_ball"
        if not result.pocketed and result.rails < (4 if breaking else 1):
            return "bad_break" if breaking else "no_rail"
        return None

    def _apply_shot(self, event: RackEvent, result: ShotResult) -> None:
        breaking = not self.shot_events
        shooter = self.turn
        opponent = self.game.opponent(shooter)
        side = self.sides[shooter]
        foul = self._foul(result, breaking)
        push = self.push_declared
        spot = 9 in result.off_table or (9 in result.pocketed and (foul is not None or push))
        self.remaining.difference_update(result.pocketed, result.off_table)
        if spot:
            self.remaining.add(9)
        self.push_available = breaking and foul is None
        self.push_declared = False
        self.push_choice = push and foul is None
        self.ball_in_hand = None
        if foul:
            side.fouls += 1
            side.foul_kinds[foul] = side.foul_kinds.get(foul, 0) + 1
            streak = self.consecutive[shooter]
            self.consecutive[shooter] = min(3 if shooter in self.warned else 2, streak + 1)
            text = FOULS[foul]
            if self.consecutive[shooter] == 3:
                self.winner = opponent
                text += " · rack lost on three consecutive fouls"
            else:
                self.ball_in_hand = "anywhere"
                if streak == 2:
                    text += " · stays on two fouls without a warning"
        else:
            self.consecutive[shooter] = 0
            if push:
                text = "Legal push-out · opponent chooses who shoots"
            elif result.pocketed:
                side.balls += len(result.pocketed)
                self.run += len(result.pocketed)
                side.best_run = max(side.best_run, self.run)
                text = "Potted " + ", ".join(map(str, result.pocketed))
                if 9 in result.pocketed:
                    self.winner = shooter
                    text += " · rack won"
            else:
                text = "Legal break" if breaking else "Legal shot · no pot"
        self.warned.discard(shooter)
        if self.winner is not None:
            self.push_available = False
        elif foul or push or not result.pocketed:
            self.turn = opponent
            self.run = 0
        self.rulings.append(Ruling(event.id, shooter, text, foul, push, spot, result))
        self.shot_events.append(event)

    def replay_candidate(self, detections: dict[str, float]) -> str | None:
        """Offer a detection only if it began after the previous confirmed result."""
        if not detections:
            return None
        latest = next(reversed(detections))
        last_confirmed = self.shot_events[-1].made_at if self.shot_events else self.game.started_at
        return latest if detections[latest] >= last_confirmed else None
