"""The score and the turn rules of decision record 0003 point 6, worked out from taps and shots."""

import itertools

from score import score
from store import Game, Tap

ANA, BOR = 1, 2
POOL = Game(1, "8-ball", ANA, BOR, breaker=ANA, started_at=0.0)
SNOOKER = Game(2, "snooker", ANA, BOR, breaker=ANA, started_at=0.0)

_ids = itertools.count(1)


def pot(player: int, at: float, points: int = 1, ball: str | None = None) -> Tap:
    return Tap(next(_ids), 1, "pot", player, at, points, ball)


def foul(player: int, at: float, points: int = 0, kind: str | None = None) -> Tap:
    return Tap(next(_ids), 1, "foul", player, at, points, foul_kind=kind)


def swap(player: int, at: float) -> Tap:
    return Tap(next(_ids), 1, "swap", player, at)


def test_the_breaker_starts_at_the_table():
    s = score(POOL, [], [])
    assert (s.turn, s.run, s.shots, s.last_tap) == (ANA, 0, 0, None)
    assert [(x.player, x.balls, x.fouls) for x in s.sides] == [(ANA, 0, 0), (BOR, 0, 0)]
    assert s.leader(points=False) is None


def test_a_pot_keeps_the_table():
    s = score(POOL, [10], [pot(ANA, 12)])
    assert (s.turn, s.run, s.shots) == (ANA, 1, 1)


def test_a_shot_without_a_pot_passes_the_table():
    assert score(POOL, [10], []).turn == BOR


def test_a_foul_passes_the_table_even_with_a_pot():
    s = score(POOL, [10], [pot(ANA, 12), foul(ANA, 13)])
    assert (s.turn, s.run) == (BOR, 0)
    assert s.side(ANA).balls == 1 and s.side(ANA).fouls == 1


def test_the_opponents_pot_does_not_keep_the_table():
    assert score(POOL, [10], [pot(BOR, 12)]).turn == BOR  # Ana shot, Bor's tap: still Ana missed


def test_a_tap_counts_for_the_shot_before_it_until_the_next_shot_starts():
    # A Potted tapped just before the next shot starts still keeps the table for that next shot...
    assert score(POOL, [10, 20], [pot(ANA, 19.9)]).turn == BOR  # Ana kept shot 1, missed shot 2
    # ...one tapped as the next shot starts counts for the next shot: Ana missed shot 1, so shot 2 was Bor's.
    assert score(POOL, [10, 20], [pot(BOR, 20.0)]).turn == BOR


def test_taps_before_the_first_shot_count_but_pass_no_turn():
    s = score(POOL, [], [pot(ANA, 5)])
    assert (s.turn, s.run, s.side(ANA).balls) == (ANA, 1, 1)


def test_swap_turn_hands_the_table_over_once_more():
    assert score(POOL, [10], [pot(ANA, 12), swap(BOR, 14)]).turn == BOR
    assert score(POOL, [10], [pot(ANA, 12), swap(BOR, 14), swap(ANA, 15)]).turn == ANA
    assert score(POOL, [10], [swap(ANA, 14)]).turn == ANA  # a missed Potted, fixed by hand


def test_swap_before_the_first_shot_changes_who_breaks():
    assert score(POOL, [10], [swap(BOR, 1), pot(BOR, 12)]).turn == BOR


def test_a_pot_after_a_manual_turn_change_counts_toward_the_new_holders_run():
    for starts in ([], [0.5]):
        taps = [pot(ANA, 1), swap(BOR, 2), pot(BOR, 3)]
        s = score(POOL, starts, taps)
        assert (s.turn, s.run, s.side(BOR).best_run) == (BOR, 1, 1)
        s = score(POOL, starts, [*taps, swap(ANA, 4), pot(ANA, 5)])
        assert (s.turn, s.run, s.side(ANA).best_run) == (ANA, 1, 1)


def test_runs_last_while_a_player_keeps_the_table():
    taps = [pot(ANA, 12), pot(ANA, 22), pot(ANA, 32), pot(BOR, 52)]
    s = score(POOL, [10, 20, 30, 40, 50], taps)  # Ana pots in 1-3, misses 4; Bor pots in 5
    assert (s.turn, s.run) == (BOR, 1)
    assert s.side(ANA).best_run == 3 and s.side(BOR).best_run == 1
    assert s.leader(points=False) == ANA


def test_two_balls_in_one_shot_both_count():
    s = score(POOL, [10], [pot(ANA, 12), pot(ANA, 13)])
    assert (s.turn, s.run, s.side(ANA).balls) == (ANA, 2, 2)


def test_snooker_points_breaks_and_penalties():
    taps = [pot(ANA, 12, 1, "red"), pot(ANA, 22, 7, "black"), foul(ANA, 32, 5, "wrong_ball")]
    s = score(SNOOKER, [10, 20, 30], taps)
    assert s.side(ANA).points == 8 and s.side(ANA).balls == 2 and s.side(ANA).best_run == 8
    assert s.side(BOR).points == 5  # the foul's penalty goes to the opponent
    assert s.side(ANA).foul_kinds == {"wrong_ball": 1}
    assert (s.turn, s.run) == (BOR, 0)
    assert s.leader(points=True) == ANA


def test_the_last_tap_is_the_newest():
    taps = [pot(ANA, 12), foul(BOR, 14)]
    assert score(POOL, [10], list(reversed(taps))).last_tap == taps[1]
