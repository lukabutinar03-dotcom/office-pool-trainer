"""The score of a game, worked out from its taps and its shots (decision records 0002 point 5, 0003 point 6).

Only the taps on the remotes (*Potted*, *Foul*, *Swap turn*) and the shots the app detected are saved. The
score, the fouls, who is at the table and the current run are worked out from them again after every change,
so *Undo* and *Swap turn* simply give new numbers.

Turns (0003 point 6). The game starts with the breaker at the table. A detected shot belongs to the player at
the table when it starts, and its taps are the ones made from its start until the next shot starts (so a
*Potted* tapped while the balls are still rolling, or just after, counts for that shot). When a shot's taps
are in, the shooter keeps the table if they include a *Potted* for the shooter and no *Foul* by the shooter;
otherwise the opponent comes to the table. The first *Swap turn* in a window settles that detected shot
using its taps so far. Manual swaps then hand the table over in tap order, and later pots count toward the
new holder's run. Before the first detected shot, only manual swaps pass the table.

A run (a break in snooker) is what the player at the table potted since they came to the table: balls in pool,
points in a kind scored in points (snooker). What differs between kinds comes from game_kinds.py.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field

from game_kinds import game_kind
from store import Game, Tap

FOUL_KINDS = ("cue_ball", "no_rail", "wrong_ball", "double_hit", "off_table", "other")


@dataclass
class Side:
    """One player's part of the score."""

    player: int
    balls: int = 0  # balls potted
    points: int = 0  # points for balls potted plus the opponent's foul penalties (kinds scored in points)
    fouls: int = 0
    foul_kinds: dict[str, int] = field(default_factory=dict)  # fouls given a kind, by kind
    best_run: int = 0  # the most potted in one visit to the table: balls, or points (snooker)


@dataclass(frozen=True)
class Score:
    sides: tuple[Side, Side]  # in the order of the game's players
    turn: int  # the player at the table
    run: int  # what the player at the table has potted in this visit: balls, or points (snooker)
    shots: int  # shots detected
    last_tap: Tap | None  # what *Undo* takes back

    def side(self, player: int) -> Side:
        return self.sides[0] if self.sides[0].player == player else self.sides[1]

    def leader(self, points: bool) -> int | None:
        """The player ahead (on points, or on balls potted), or None when level."""
        a, b = self.sides
        key = (lambda s: s.points) if points else (lambda s: s.balls)
        if key(a) == key(b):
            return None
        return a.player if key(a) > key(b) else b.player


def score(game: Game, shot_starts: list[float], taps: list[Tap]) -> Score:
    """The score from the game's shots (their start times) and its taps that were not taken back."""
    points = game_kind(game.kind).points
    sides = (Side(game.player1), Side(game.player2))
    by_player = {s.player: s for s in sides}
    taps = sorted(taps, key=lambda t: (t.made_at, t.id))
    starts = sorted(shot_starts)

    for tap in taps:
        side = by_player[tap.player]
        if tap.action == "pot":
            side.balls += 1
            side.points += tap.points
        elif tap.action == "foul":
            side.fouls += 1
            if tap.foul_kind is not None:
                side.foul_kinds[tap.foul_kind] = side.foul_kinds.get(tap.foul_kind, 0) + 1
            by_player[game.opponent(tap.player)].points += tap.points

    # Taps by shot: window 0 is before the first shot, window i the taps of shot i.
    windows: list[list[Tap]] = [[] for _ in range(len(starts) + 1)]
    for tap in taps:
        windows[bisect_right(starts, tap.made_at)].append(tap)

    holder = game.breaker
    run = 0
    for number, window in enumerate(windows):
        pending_shot = number > 0
        potted = fouled = False
        for tap in window:
            if tap.action == "swap":
                # Settle the detected shot first, as the remote did before offering the swap.
                if not pending_shot or (potted and not fouled):
                    holder = game.opponent(holder)
                run = 0
                pending_shot = False
            elif tap.player == holder:
                if tap.action == "pot":
                    potted = True
                    run += tap.points if points else 1
                    side = by_player[holder]
                    side.best_run = max(side.best_run, run)
                else:
                    fouled = True
        if pending_shot and (not potted or fouled):
            holder = game.opponent(holder)
            run = 0

    return Score(
        sides=sides,
        turn=holder,
        run=run,
        shots=len(starts),
        last_tap=taps[-1] if taps else None,
    )
