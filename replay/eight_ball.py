"""Replay confirmed WPA 8-ball shots and scorekeeper decisions (Rules of Play, 2026-10-21)."""

from dataclasses import dataclass, field

from score import FOUL_KINDS, Side
from store import Game, RackEvent

GROUPS = {"solids": frozenset(range(1, 8)), "stripes": frozenset(range(9, 16))}
BALLS = frozenset(range(1, 16))
POCKETS = ("head-left", "head-right", "side-left", "side-right", "foot-left", "foot-right")


@dataclass
class Rack:
    turn: int
    sides: dict[int, Side]
    original_breaker: int
    started_at: float
    breaking: bool = True
    down: set[int] = field(default_factory=set)
    groups: dict[int, str] = field(default_factory=dict)
    placement: str = "head_string"
    choices: tuple[str, ...] = ()
    notice: str = ""
    winner: int | None = None
    shots: int = 0
    run: int = 0
    last: RackEvent | None = None
    revision: str = "0:0"
    history: list[RackEvent] = field(default_factory=list)

    def targets(self) -> set[int]:
        """Balls the current shooter may call, including the open-table exception for a cleared group."""
        if self.breaking or self.winner is not None or self.choices:
            return set()
        if self.groups:
            return (GROUPS[self.groups[self.turn]] - self.down) or {8}
        targets = BALLS - self.down - {8}
        if any(group <= self.down for group in GROUPS.values()):
            targets |= {8}
        return targets

    def replay_candidates(self, detections: dict[str, float]) -> list[str]:
        """Offer detections from this rack in capture order, after the last attached replay."""
        latest = next((e.detail["replay"] for e in reversed(self.history) if e.detail.get("replay")), None)
        keys = [key for key, start in detections.items() if start >= self.started_at]
        if latest is None:
            return keys
        return keys[keys.index(latest) + 1 :] if latest in keys else []

    def view(self, detections: dict[str, float]) -> dict:
        last = self.last
        return {
            "breaking": self.breaking,
            "placement": self.placement,
            "choices": self.choices,
            "notice": self.notice,
            "winner": self.winner,
            "remaining": sorted(BALLS - self.down),
            "targets": sorted(self.targets()),
            "groups": self.groups,
            "group_balls": [
                {"group": group, "remaining": sorted(GROUPS[group] - self.down)} for group in GROUPS
            ],
            "pockets": POCKETS,
            "revision": self.revision,
            "candidates": self.replay_candidates(detections),
            "history": [{"id": event.id, "player": event.player, **event.detail} for event in self.history],
            "can_undo": last is not None,
            "last_event": None
            if last is None
            else {
                "id": last.id,
                "player": last.player,
                "action": last.action,
                "potted": last.detail.get("potted", []),
                "foul": last.detail.get("foul"),
            },
        }

    def group_score(self, player: int) -> int | None:
        if not self.groups:
            return None
        return len(GROUPS[self.groups[player]] & self.down)

    def shot(self, data: dict) -> dict:
        """Validate one phone submission and normalize its fields for storage."""
        if self.winner is not None or self.choices:
            raise ValueError("Resolve the rack before recording another shot.")
        potted = self._shot_balls(data.get("potted", []))
        off = self._shot_balls(data.get("off", []))
        if set(potted).intersection(off):
            raise ValueError("A ball cannot be pocketed and off the table on the same shot.")
        foul = data.get("foul")
        if foul is not None and foul not in FOUL_KINDS:
            raise ValueError("Choose a foul.")
        foul = foul or ("off_table" if off else None)
        mode = data.get("mode", "uncalled")
        ball, pocket, made = data.get("ball"), data.get("pocket"), data.get("made_pocket")
        short_break = data.get("short_break")
        if self.breaking:
            if mode != "uncalled" or any(value is not None for value in (ball, pocket, made)):
                raise ValueError("The break has no called ball or pocket.")
            if not potted and not foul and type(short_break) is not bool:
                raise ValueError("Say whether at least four object balls reached a rail.")
        elif mode in ("called", "obvious"):
            if type(ball) is not int or ball not in self.targets():
                raise ValueError("Choose a legal ball for this shot.")
            if mode == "called":
                if pocket not in POCKETS or (ball in potted and made not in POCKETS):
                    raise ValueError("Choose the called pocket and where the called ball went in.")
            elif ball not in potted or pocket is not None or made is not None:
                raise ValueError("Select the ball that went into its obvious pocket.")
        elif mode not in ("safety", "uncalled") or any(value is not None for value in (ball, pocket, made)):
            raise ValueError("Choose how the shot was played.")
        return {
            "potted": potted,
            "off": off,
            "foul": foul,
            "mode": mode,
            "ball": ball,
            "pocket": pocket,
            "made_pocket": made if ball in potted else None,
            "short_break": self.breaking and not potted and short_break is True,
        }

    def _shot_balls(self, balls: object) -> list[int]:
        if not isinstance(balls, list) or any(
            type(b) is not int or b not in BALLS - self.down for b in balls
        ):
            raise ValueError("Choose only numbered balls still on the table.")
        if len(set(balls)) != len(balls):
            raise ValueError("Select each ball once.")
        return sorted(balls)


def new_rack(game: Game, breaker: int, started_at: float) -> Rack:
    return Rack(breaker, {player: Side(player) for player in game.players}, breaker, started_at)


def play(game: Game, events: list[RackEvent]) -> Rack:
    rack = new_rack(game, game.breaker, game.started_at)
    for event in events:
        if event.undone:
            continue
        if event.action == "shot":
            _play_shot(game, rack, event.detail)
            rack.history.append(event)
        elif event.action == "stalemate":
            rack = new_rack(game, rack.original_breaker, event.detail.get("started_at", rack.started_at))
        else:
            choice = event.detail["choice"]
            if choice in ("rebreak", "other_rebreak"):
                breaker = rack.turn if choice == "rebreak" else game.opponent(rack.turn)
                rack = new_rack(game, breaker, event.detail.get("started_at", rack.started_at))
            else:
                rack.choices = ()
                scratched = rack.last is not None and rack.last.detail.get("foul") == "cue_ball"
                rack.placement = (
                    "head_string"
                    if scratched or choice in ("head_string", "spot_head_string")
                    else "position"
                )
                rack.notice = "Spot the 8-ball before shooting." if choice.startswith("spot") else ""
        rack.last = event
    newest = events[-1].id if events else 0
    rack.revision = f"{newest}:{rack.last.id if rack.last else 0}"
    return rack


def _play_shot(game: Game, rack: Rack, shot: dict) -> None:
    shooter = rack.turn
    opponent = game.opponent(shooter)
    side = rack.sides[shooter]
    potted, off, foul = shot["potted"], shot["off"], shot["foul"]
    ball, mode = shot["ball"], shot["mode"]
    targets = rack.targets()
    rack.shots += 1
    rack.notice = ""
    rack.placement = "position"
    rack.down.update(potted)
    rack.down.update(off)
    side.balls += len(potted) - int(rack.breaking and 8 in potted)
    if foul:
        side.fouls += 1
        side.foul_kinds[foul] = side.foul_kinds.get(foul, 0) + 1

    if rack.breaking:
        _break_result(rack, opponent, shot)
        credited = len(potted) - int(8 in potted)
    else:
        made_call = (
            ball in targets
            and ball in potted
            and (mode == "obvious" or (mode == "called" and shot["pocket"] == shot["made_pocket"]))
        )
        if 8 in off or 8 in potted:
            _eight_result(rack, shooter, opponent, potted, foul, 8 in targets, ball == 8 and made_call)
        elif foul:
            rack.turn = opponent
            rack.placement = "anywhere"
        elif made_call:
            if not rack.groups:
                group = "solids" if ball < 8 else "stripes"
                other = "solids" if group == "stripes" else "stripes"
                rack.groups = {shooter: group, opponent: other}
        else:
            rack.turn = opponent
        credited = sum(n in GROUPS[rack.groups[shooter]] for n in potted) if made_call and rack.groups else 0
        if rack.winner == shooter:
            credited = 1

    if not foul:
        rack.run += credited
        side.best_run = max(side.best_run, rack.run)
    if rack.turn != shooter or foul:
        rack.run = 0


def _break_result(rack: Rack, opponent: int, shot: dict) -> None:
    potted, off, foul = shot["potted"], shot["off"], shot["foul"]
    rack.breaking = False
    rack.down.discard(8)
    if 8 in potted:
        rack.notice = "8-ball pocketed on the break."
        rack.choices = ("spot_head_string" if foul else "spot", "rebreak")
        if foul:
            rack.turn = opponent
    elif foul:
        rack.turn = opponent
        rack.notice = "Foul on the break."
        if 8 in off:
            rack.notice = "8-ball driven off the table. Spot it before shooting."
        accept, in_hand = ("spot_accept", "spot_head_string") if 8 in off else ("accept", "head_string")
        rack.choices = (in_hand,) if foul == "cue_ball" else (accept, in_hand)
    elif shot["short_break"]:
        rack.turn = opponent
        rack.notice = "Illegal break. Fewer than four object balls reached a rail."
        rack.choices = ("accept", "rebreak", "other_rebreak")
    elif not potted:
        rack.turn = opponent


def _eight_result(
    rack: Rack,
    shooter: int,
    opponent: int,
    potted: list[int],
    foul: str | None,
    eligible: bool,
    made_call: bool,
) -> None:
    if 8 not in potted:
        rack.notice = "8-ball driven off the table."
    elif foul:
        rack.notice = "8-ball pocketed on a foul."
    elif not eligible:
        rack.notice = "8-ball pocketed before a group was cleared."
    elif not made_call:
        rack.notice = "8-ball pocketed without making the called shot."
    else:
        rack.notice = "8-ball legally pocketed."
        rack.winner = shooter
        return
    rack.winner = opponent
