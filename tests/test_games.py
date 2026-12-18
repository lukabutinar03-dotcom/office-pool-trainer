"""The game state machine, with the cases decision record 0002 point 4 asks for: retries count once, two
*End game* taps end the game once, commands from an out-of-date view are refused, two phones scoring at once
both count, and *Undo* takes back the tap it names. The turn rules themselves are in test_score.py."""

import itertools
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest
from game_kinds import CUE_BALL, GAME_KINDS, WPA_EDITION, BallType, GameKind
from games import GAME_OVER_SECONDS, Table, start_of_day
from shot_replay import ShotReplay
from shots import Shot
from store import DB_NAME, Store

NOON = datetime(2026, 12, 3, 12, 0).timestamp()


class Clock:
    def __init__(self, now: float = NOON) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeShots:
    def __init__(self) -> None:
        self.has_shot = False
        self.calls: list[str] = []

    def replay_last(self) -> bool:
        self.calls.append("replay")
        return self.has_shot

    def skip(self) -> bool:
        self.calls.append("skip")
        return True

    def add_listener(self, listener) -> None:
        self.listener = listener


ids = (f"command-{n:04d}" for n in itertools.count())


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / DB_NAME)
    yield s
    s.close()


@pytest.fixture
def shots():
    return FakeShots()


@pytest.fixture
def table(store, shots, clock):
    return Table(store, shots, clock=clock)


def send(
    table: Table, action: str, version: int | None = None, command_id: str | None = None, **args
) -> dict:
    """A tap on a remote that shows the current state (unless `version` says otherwise)."""
    game = table.view()["game"]
    command = {
        "id": command_id or next(ids),
        "action": action,
        "version": table.version,
        "game": game["id"] if game else None,
        **args,
    }
    if version is not None:
        command["version"] = version
    return table.command(command)


def ok(answer: dict) -> dict:
    assert answer["ok"], answer
    return answer


def add_players(table: Table, *names: str) -> list[int]:
    action = "add_tournament_player" if table.state == "idle" else "add_player"
    for name in names:
        ok(send(table, action, name=name))
    view = table.view()
    return [next(p["id"] for p in view["players"] if p["name"] == n) for n in names]


def start(table: Table, *names: str, kind: str = "8-ball", rulebook: str | None = None) -> list[int]:
    """Set up and start a game between two new players; returns their ids."""
    ok(send(table, "new_game"))
    ok(send(table, "kind", kind=kind, rulebook=rulebook))
    players = add_players(table, *names)
    ok(send(table, "start"))
    return players


def test_result_only_game_counts_camera_shots_and_saves_winner_after_restart(table, store, clock, shots):
    ok(send(table, "new_game", result_only=True))
    assert table.view()["setup"]["result_only"]
    first, second = add_players(table, "Ana", "Bor")
    ok(send(table, "start"))
    assert table.view()["game"]["score"] is None

    clock.now += 3
    table.shot_detected(Shot(6.0, 9.0), now=10.0)  # started before the game
    table.shot_detected(Shot(8.0, 9.0), now=10.0)
    assert not send(table, "pot", player=first)["ok"]
    assert not send(table, "swap")["ok"]

    restarted = Table(store, shots, clock=clock)
    assert restarted.view()["game"]["detected_shots"] == 1
    assert restarted.view()["game"]["score"] is None
    ok(send(restarted, "end", winner=second))
    last = restarted.view()["last"]
    assert last["winner"] == second
    assert last["all_time"] == [0, 1]
    assert last["score"] is None

    ok(send(restarted, "rematch", breaker=first))
    assert restarted.view()["game"]["result_only"]
    assert restarted.view()["game"]["detected_shots"] == 0


@pytest.mark.parametrize("start_action", ["draw_tournament", "start_tournament"])
def test_result_only_tournament_advances_declared_winner(table, store, clock, start_action):
    players = add_players(table, "Ana", "Bor", "Cene")
    ok(send(table, start_action, kind="9-ball", players=players, result_only=True))
    opening, _ = table.view()["tournament"]["rounds"][0]
    first, second = opening["players"]
    if start_action == "draw_tournament":
        ok(send(table, "start_match", match=0, breaker=first))
    assert table.view()["game"]["result_only"]
    assert table.view()["game"]["score"] is None
    ok(send(table, "end", winner=second))

    table = Table(store, clock=clock)
    final = table.view()["tournament"]["rounds"][1][0]
    assert second in final["players"]
    ok(send(table, "start_match", match=0, breaker=second))
    assert table.view()["game"]["result_only"]
    assert table.view()["game"]["score"] is None
    ok(send(table, "end", winner=second))
    assert table.view()["tournament"]["winner"] == second


def test_tournament_bye_abandoned_match_and_restart(table, store, clock):
    ok(send(table, "new_game"))
    players = add_players(table, "Ana", "Bor", "Cene")
    ok(send(table, "cancel"))
    ok(send(table, "draw_tournament", kind="9-ball", players=players))
    opening, bye = table.view()["tournament"]["rounds"][0]
    assert bye["winner"] == bye["players"][0]
    assert set(opening["players"] + [bye["winner"]]) == set(players)

    first, second = opening["players"]
    version = table.version
    ok(send(table, "start_match", match=0, breaker=first))
    assert table.view()["game"]["score"] is not None
    assert send(table, "start_match", version=version, match=0, breaker=first)["conflict"]
    game_id = table.view()["game"]["id"]
    table = Table(store, clock=clock)
    assert table.view()["tournament"]["rounds"][0][0]["game"] == game_id
    ok(send(table, "end", winner=None))
    assert table.view()["tournament"]["rounds"][0][0] == opening
    assert table.view()["last"]["tournament_match"]
    assert not send(table, "rematch", breaker=first)["ok"]

    ok(send(table, "start_match", match=0, breaker=first))
    ok(send(table, "end", winner=second))
    final = table.view()["tournament"]["rounds"][1][0]
    assert final["players"] == [second, bye["winner"]]
    ok(send(table, "start_match", match=0, breaker=second))
    ok(send(table, "end", winner=second))
    assert table.view()["tournament"]["winner"] == second
    assert store.last_game().winner == second


def test_tournament_rejects_duplicate_entrants_and_cancel_clears_draw(table):
    ok(send(table, "new_game"))
    first, second = add_players(table, "Ana", "Bor")
    ok(send(table, "cancel"))
    assert not send(table, "draw_tournament", kind="8-ball", players=[first, first])["ok"]
    assert table.view()["tournament"] is None
    ok(send(table, "draw_tournament", kind="8-ball", players=[first, second]))
    assert not send(table, "draw_tournament", kind="8-ball", players=[first, second])["ok"]
    ok(send(table, "clear_tournament"))
    assert table.view()["tournament"] is None


@pytest.fixture
def wpa(table):
    ok(send(table, "new_game"))
    ok(send(table, "kind", kind="8-ball", rulebook=WPA_EDITION))
    players = add_players(table, "Ana", "Bor")
    ok(send(table, "start"))
    return players


def rack_score(table):
    return table.view()["game"]["score"]


def rack_action(table, action="rack_shot", **args):
    score = rack_score(table)
    return send(table, action, **{"revision": score["rack"]["revision"], "player": score["turn"], **args})


def test_wpa_groups_follow_a_legal_call_and_track_incidental_balls(table, wpa):
    ana, bor = wpa
    ok(rack_action(table, potted=[1, 15]))
    assert rack_score(table)["turn"] == ana
    assert not rack_score(table)["rack"]["groups"]
    assert [p["score"] for p in rack_score(table)["players"]] == [None, None]
    ok(rack_action(table, potted=[2, 9], ball=2, mode="called", pocket="head-left", made_pocket="head-right"))
    assert rack_score(table)["turn"] == bor
    assert not rack_score(table)["rack"]["groups"]
    ok(rack_action(table, potted=[3, 10], mode="obvious", ball=10))
    score = rack_score(table)
    assert score["turn"] == bor
    assert score["rack"]["groups"] == {bor: "stripes", ana: "solids"}
    assert score["rack"]["group_balls"] == [
        {"group": "solids", "remaining": [4, 5, 6, 7]},
        {"group": "stripes", "remaining": [11, 12, 13, 14]},
    ]
    assert not rack_action(table, potted=[4], mode="obvious", ball=4)["ok"]
    ok(rack_action(table, potted=[11], mode="safety"))
    assert rack_score(table)["turn"] == ana
    assert 11 not in rack_score(table)["rack"]["remaining"]
    ok(rack_action(table, potted=[12], off=[4]))
    assert rack_score(table)["turn"] == bor
    assert rack_score(table)["rack"]["placement"] == "anywhere"
    assert 12 not in rack_score(table)["rack"]["remaining"]
    score = rack_score(table)
    assert [p["score"] for p in score["players"]] == [4, 5]
    assert score["leader"] == bor
    assert score["players"][0]["foul_kinds"] == {"off_table": 1}
    assert score["rack"]["last_event"]["potted"] == [12]
    assert score["rack"]["last_event"]["foul"] == "off_table"


@pytest.mark.parametrize(
    ("shot", "choices", "decision", "other", "placement", "breaking"),
    [
        ({"short_break": True}, ("accept", "rebreak", "other_rebreak"), "accept", True, "position", False),
        ({"short_break": True}, ("accept", "rebreak", "other_rebreak"), "rebreak", True, "head_string", True),
        (
            {"short_break": True},
            ("accept", "rebreak", "other_rebreak"),
            "other_rebreak",
            False,
            "head_string",
            True,
        ),
        ({"potted": [8, 1]}, ("spot", "rebreak"), "spot", False, "position", False),
        ({"potted": [8, 1]}, ("spot", "rebreak"), "rebreak", False, "head_string", True),
        (
            {"potted": [8], "foul": "cue_ball"},
            ("spot_head_string", "rebreak"),
            "rebreak",
            True,
            "head_string",
            True,
        ),
        (
            {"potted": [8], "foul": "cue_ball"},
            ("spot_head_string", "rebreak"),
            "spot_head_string",
            True,
            "head_string",
            False,
        ),
        ({"off": [8, 1]}, ("spot_accept", "spot_head_string"), "spot_accept", True, "position", False),
        ({"foul": "cue_ball"}, ("head_string",), "head_string", True, "head_string", False),
        (
            {"off": [8], "foul": "cue_ball"},
            ("spot_head_string",),
            "spot_head_string",
            True,
            "head_string",
            False,
        ),
        ({"foul": "other"}, ("accept", "head_string"), "head_string", True, "head_string", False),
        ({"off": [1]}, ("accept", "head_string"), "accept", True, "position", False),
    ],
)
def test_wpa_break_decisions(table, wpa, shot, choices, decision, other, placement, breaking):
    ok(rack_action(table, **shot))
    rack = rack_score(table)["rack"]
    assert rack["choices"] == choices
    assert rack["winner"] is None and not rack["groups"]
    assert not rack_action(table, potted=[2])["ok"]
    assert not rack_action(table, "rack_choice", choice="anything else")["ok"]
    ok(rack_action(table, "rack_choice", choice=decision))
    score = rack_score(table)
    rack = score["rack"]
    assert score["turn"] == wpa[int(other)]
    assert rack["placement"] == placement and rack["breaking"] == breaking and not rack["choices"]
    assert 8 in rack["remaining"]
    assert (1 in rack["remaining"]) == (breaking or (1 not in (shot.get("potted", []) + shot.get("off", []))))
    if decision.startswith("spot"):
        assert rack["notice"] == "Spot the 8-ball before shooting."
    ok(rack_action(table, "rack_undo"))
    assert rack_score(table)["rack"]["choices"] == choices


@pytest.mark.parametrize(
    ("clear_group", "shot", "did_win"),
    [
        (False, {"potted": [8]}, False),
        (False, {"potted": [2, 3, 4, 5, 6, 7, 8]}, False),
        (True, {"potted": [8], "ball": 8, "mode": "obvious"}, True),
        (True, {"potted": [8], "ball": 8, "mode": "obvious", "foul": "cue_ball"}, False),
        (
            True,
            {"potted": [8], "ball": 8, "mode": "called", "pocket": "side-left", "made_pocket": "side-right"},
            False,
        ),
        (True, {"potted": [8], "mode": "safety"}, False),
        (True, {"off": [8]}, False),
    ],
)
def test_wpa_rack_win_or_loss_can_be_corrected_before_saving(table, wpa, clear_group, shot, did_win):
    ana, bor = wpa
    ok(rack_action(table, potted=[9]))
    ok(rack_action(table, potted=list(range(1, 8)) if clear_group else [1], mode="obvious", ball=1))
    ok(rack_action(table, **shot))
    winner = ana if did_win else bor
    assert rack_score(table)["rack"]["winner"] == winner
    assert not send(table, "end", winner=None)["ok"]
    ok(rack_action(table, "rack_undo"))
    assert rack_score(table)["rack"]["winner"] is None and 8 in rack_score(table)["rack"]["remaining"]
    ok(rack_action(table, **shot))
    ok(send(table, "end", winner=winner))
    assert table.view()["last"]["winner"] == winner
    assert table.view()["last"]["rulebook"] == WPA_EDITION


@pytest.mark.parametrize("call", [1, 8])
def test_wpa_open_table_exception_and_legal_dry_break(table, wpa, call):
    ana, bor = wpa
    assert not rack_action(table)["ok"]
    ok(rack_action(table, short_break=False))
    assert rack_score(table)["turn"] == bor and rack_score(table)["rack"]["placement"] == "position"
    ok(rack_action(table, mode="safety", potted=list(range(9, 16))))
    assert rack_score(table)["turn"] == ana
    assert 8 in rack_score(table)["rack"]["targets"]
    ok(
        rack_action(
            table, mode="called", ball=call, pocket="foot-right", made_pocket="foot-right", potted=[1, 8]
        )
    )
    assert rack_score(table)["rack"]["winner"] == (ana if call == 8 else bor)
    assert not rack_score(table)["rack"]["groups"]


def test_wpa_restart_retry_undo_and_delayed_phone_commands(table, store, clock, wpa):
    ana, bor = wpa
    stale = rack_score(table)["rack"]["revision"]
    game_id = table.view()["game"]["id"]
    payload = {"command_id": "wpa-shot-1", "revision": stale, "potted": [1]}
    ok(rack_action(table, **payload))
    table = Table(store, clock=clock)
    assert rack_action(table, **payload)["repeat"]
    assert rack_score(table)["shots"] == 1
    assert rack_action(table, revision=stale, potted=[2])["conflict"]
    assert not rack_action(table, potted=[1])["ok"]
    assert not send(table, "pot", player=ana)["ok"]
    ok(rack_action(table, "rack_undo"))
    assert rack_score(table)["shots"] == 0
    assert rack_action(table, revision=stale, potted=[2])["conflict"]
    ok(rack_action(table, potted=[1]))
    ok(rack_action(table, "rack_stalemate"))
    assert rack_score(table)["rack"]["breaking"] and rack_score(table)["turn"] == ana
    ok(send(table, "end", winner=None))
    ok(send(table, "rematch", breaker=bor))
    assert table.view()["game"]["rulebook"] == WPA_EDITION
    assert not rack_action(table, game=game_id, potted=[2])["ok"]


def test_wpa_eight_ball_live_detection_does_not_score_and_replays_the_selected_key(store, clock):
    shots = ShotReplay(clock=clock, trails=False)
    review = Mock(wraps=shots.replay_by_key)
    shots.replay_by_key = review
    table = Table(store, shots, clock=clock)
    ana, bor = start(table, "Ana", "Bor", kind="8-ball", rulebook=WPA_EDITION)
    started = clock.now
    assert rack_score(table)["rack"]["latest_replay"] is None
    clock.now += 3
    first = shots.add(Shot(started + 1, started + 2), now=clock.now)
    shown = rack_score(table)
    assert shown["rack"]["latest_replay"] == first.key
    clock.now += 2
    second = shots.add(Shot(started + 3, started + 4), now=clock.now)
    current = rack_score(table)
    assert current["rack"]["latest_replay"] == second.key
    assert current["rack"]["revision"] == shown["rack"]["revision"]
    assert current["shots"] == 0 and current["turn"] == ana

    # A phone still showing the older clip must never replay the newer one instead.
    assert not send(table, "rack_replay", replay=first.key)["ok"]
    review.assert_called_once_with(first.key)
    ok(send(table, "rack_replay", replay=second.key))
    assert shots.frame_time(clock.now) == second.start

    ok(rack_action(table, potted=[1, 15], foul="cue_ball"))
    score = rack_score(table)
    assert score["turn"] == bor and score["shots"] == 1
    assert score["rack"]["last_event"]["potted"] == [1, 15]
    ok(rack_action(table, "rack_undo"))
    assert rack_score(table)["shots"] == 0 and rack_score(table)["turn"] == ana


def test_wpa_eight_ball_rerack_excludes_detections_from_the_previous_break(store, clock):
    shots = ShotReplay(clock=clock, trails=False)
    table = Table(store, shots, clock=clock)
    start(table, "Ana", "Bor", kind="8-ball", rulebook=WPA_EDITION)
    started = clock.now
    clock.now += 3
    old_break = shots.add(Shot(started + 1, started + 2), now=clock.now)
    ok(rack_action(table, potted=[8]))
    stale_revision = rack_score(table)["rack"]["revision"]
    ok(rack_action(table, "rack_choice", choice="rebreak"))
    clock.now += 3
    crossing = shots.add(Shot(started + 2, started + 5), now=clock.now)
    assert rack_score(table)["rack"]["latest_replay"] is None
    new_break = shots.add(Shot(started + 4, started + 5), now=clock.now)
    table = Table(store, shots, clock=clock)

    assert rack_score(table)["rack"]["latest_replay"] == new_break.key
    assert rack_action(table, revision=stale_revision, potted=[1])["conflict"]
    for clip in (old_break, crossing):
        assert not send(table, "rack_replay", replay=clip.key)["ok"]
    ok(rack_action(table, potted=[1]))


def test_wpa_tournament_advances_using_the_rack_winner(table):
    ok(send(table, "new_game"))
    players = add_players(table, "Ana", "Bor")
    ok(send(table, "cancel"))
    ok(send(table, "draw_tournament", kind="8-ball", rulebook=WPA_EDITION, players=players))
    first, second = table.view()["tournament"]["rounds"][0][0]["players"]
    ok(send(table, "start_match", match=0, breaker=first))
    ok(rack_action(table, potted=[1]))
    ok(rack_action(table, potted=[8]))
    assert not send(table, "end", winner=first)["ok"]
    ok(send(table, "end", winner=second))
    assert table.view()["tournament"]["winner"] == second


def test_wpa_today_tally_and_new_games_use_the_current_edition(table, store, clock, monkeypatch, wpa):
    ana, bor = wpa
    casual = store.start_game("8-ball", ana, bor, ana, clock())
    store.end_game(casual.id, bor, clock())
    clock.now += 1
    assert table.view()["game"]["today"] == [0, 0]
    ok(rack_action(table, potted=list(range(9, 16))))
    ok(rack_action(table, potted=[8], mode="obvious", ball=8))
    ok(send(table, "end", winner=ana))
    assert table.view()["last"]["today"] == [1, 0]
    monkeypatch.setitem(GAME_KINDS, "8-ball", replace(GAME_KINDS["8-ball"], rules_edition="2027-01-01"))
    ok(send(table, "rematch", breaker=bor))
    assert table.view()["game"]["rulebook"] == "2027-01-01"
    ok(send(table, "end", winner=None))
    ok(send(table, "new_game"))
    assert table.view()["setup"]["rulebook"] == "2027-01-01"
    ok(send(table, "kind", kind="8-ball"))
    for player in wpa:
        ok(send(table, "pick", player=player))
    ok(send(table, "start"))
    assert table.view()["game"]["today"] == [0, 1]


def ruling(table, action, **args):
    revision = args.pop("revision", rack_score(table)["rack"]["revision"])
    return send(table, "rack", revision=revision, ruling=action, **args)


def confirm_shot(table, first=1, pocketed=(), off_table=(), **args):
    return ruling(table, "shot", first=first, pocketed=list(pocketed), off_table=list(off_table), **args)


def undo_ruling(table):
    ok(ruling(table, "undo", event=rack_score(table)["rack"]["last_action"]["id"]))


def test_wpa_combination_wins_and_can_be_corrected_before_saving(table, store, clock):
    ana, bor = start(table, "Ana", "Bor", kind="9-ball", rulebook=WPA_EDITION)
    rack = rack_score(table)["rack"]
    assert rack["edition"] == WPA_EDITION and rack["target"] == 1
    assert rack["ball_in_hand"] == "head_string"
    assert not send(table, "pot", player=ana)["ok"]
    assert not confirm_shot(table, pocketed=(1, 1))["ok"]
    assert not confirm_shot(table, pocketed=(1,), off_table=(1,))["ok"]
    ok(confirm_shot(table, pocketed=(1, 4)))
    assert rack_score(table)["turn"] == ana
    assert rack_score(table)["rack"]["target"] == 2
    assert not confirm_shot(table, first=4, pocketed=(9,))["ok"]
    ok(confirm_shot(table, first=2, pocketed=(9,)))
    assert rack_score(table)["rack"]["winner"] == ana
    assert not send(table, "end", winner=bor)["ok"]
    assert not ruling(table, "abandon")["ok"]

    table = Table(store, clock=clock)
    rack = rack_score(table)["rack"]
    named = rack["last_action"]["id"]
    assert not ruling(table, "undo", event=named - 1)["ok"]
    undo_ruling(table)
    assert not ruling(table, "undo", event=named)["ok"]
    assert rack_score(table)["rack"]["winner"] is None
    ok(confirm_shot(table, first=3, pocketed=(9,)))
    rack = rack_score(table)["rack"]
    assert rack["target"] == 2 and rack["history"][-1]["spot_nine"]
    assert rack["history"][-1]["foul"] == "wrong_ball"
    assert rack_score(table)["turn"] == bor and rack["ball_in_hand"] == "anywhere"
    ok(confirm_shot(table, first=2, pocketed=(9,)))
    ok(ruling(table, "save"))
    assert table.view()["last"]["winner"] == bor


def test_wpa_break_and_push_out_choices(table):
    ana, bor = start(table, "Ana", "Bor", kind="9-ball", rulebook=WPA_EDITION)
    assert not ruling(table, "push_out")["ok"]
    assert not confirm_shot(table)["ok"]  # a dry break needs a rail ruling
    ok(confirm_shot(table, rails=3))
    rack = rack_score(table)["rack"]
    assert rack["history"][-1]["foul"] == "bad_break"
    assert rack["ball_in_hand"] == "anywhere" and not rack["push_available"]
    undo_ruling(table)
    ok(confirm_shot(table, rails=4))
    assert rack_score(table)["turn"] == bor and rack_score(table)["rack"]["push_available"]
    ok(ruling(table, "push_out"))
    ok(confirm_shot(table, first=8, pocketed=(5, 9)))
    rack = rack_score(table)["rack"]
    assert rack["push_choice"] and rack["history"][-1]["spot_nine"]
    assert 5 not in rack["remaining"] and rack["target"] == 1
    assert rack_score(table)["turn"] == ana and rack["ball_in_hand"] is None
    assert not confirm_shot(table, rails=1)["ok"]
    ok(ruling(table, "take"))
    assert rack_score(table)["turn"] == ana
    undo_ruling(table)
    ok(ruling(table, "hand_back"))
    assert rack_score(table)["turn"] == bor and not rack_score(table)["rack"]["push_available"]

    undo_ruling(table)
    undo_ruling(table)
    ok(confirm_shot(table, first=None, off_table=(3, 9)))
    rack = rack_score(table)["rack"]
    assert rack["history"][-1]["foul"] == "off_table"
    assert rack["history"][-1]["spot_nine"] and 3 not in rack["remaining"]
    assert not rack["push_choice"] and rack["ball_in_hand"] == "anywhere"


def test_wpa_three_foul_loss_requires_a_warning_and_streaks_are_per_player(table):
    ana, bor = start(table, "Ana", "Bor", kind="9-ball", rulebook=WPA_EDITION)
    ok(confirm_shot(table, foul="cue_ball"))
    ok(confirm_shot(table, rails=0))
    ok(confirm_shot(table, foul="double_hit"))
    ok(confirm_shot(table, rails=1))  # Bor's legal shot resets only Bor's streak
    rack = rack_score(table)["rack"]
    assert rack["needs_warning"] and not rack["warned"]
    assert [p["consecutive"] for p in rack_score(table)["players"]] == [2, 0]
    ok(confirm_shot(table, first=None))
    assert rack_score(table)["rack"]["winner"] is None
    assert rack_score(table)["players"][0]["consecutive"] == 2
    ok(confirm_shot(table, rails=1))
    ok(ruling(table, "warn"))
    assert rack_score(table)["rack"]["warned"]
    ok(confirm_shot(table, first=None))
    assert rack_score(table)["rack"]["winner"] == bor
    undo_ruling(table)
    assert rack_score(table)["rack"]["warned"] and rack_score(table)["turn"] == ana
    ok(confirm_shot(table, rails=1))
    assert rack_score(table)["players"][0]["consecutive"] == 0


def test_wpa_detections_attach_by_key_and_retries_and_stale_rulings_cannot_duplicate(store, clock):
    shots = ShotReplay(clock=clock, trails=False)
    table = Table(store, shots, clock=clock)
    start(table, "Ana", "Bor", kind="9-ball", rulebook=WPA_EDITION)
    now = clock.now
    crossing = shots.add(Shot(now - 1, now + 1), now=now + 1)
    assert rack_score(table)["rack"]["candidates"] == []
    clock.now += 3
    clip = shots.add(Shot(now + 1, now + 2), now=clock.now)
    assert rack_score(table)["rack"]["candidates"] == [clip.key]
    assert not confirm_shot(table, pocketed=(1,), replay=crossing.key)["ok"]
    assert rack_score(table)["shots"] == 0
    command = dict(revision="0:0", command_id="confirmed-01", replay=clip.key, pocketed=(1,))
    ok(confirm_shot(table, **command))
    assert confirm_shot(table, **command)["repeat"]
    assert not confirm_shot(table, revision="0:0", first=2, pocketed=(2,))["ok"]
    assert not confirm_shot(table, first=2, pocketed=(2,), replay=clip.key)["ok"]
    ok(send(table, "rack_replay", replay=clip.key))
    undo_ruling(table)
    assert not confirm_shot(table, revision="0:0", pocketed=(1,))["ok"]
    ok(confirm_shot(table, pocketed=(1,), replay=clip.key))
    assert rack_score(table)["shots"] == 1


def test_wpa_replay_candidates_follow_shots_instead_of_confirmation_times(store, clock):
    shots = ShotReplay(clock=clock, trails=False)
    table = Table(store, shots, clock=clock)
    start(table, "Ana", "Bor", kind="9-ball", rulebook=WPA_EDITION)
    start_time = clock.now
    clock.now += 3
    first = shots.add(Shot(start_time + 1, start_time + 2), now=clock.now)
    clock.now += 2
    second = shots.add(Shot(start_time + 3, start_time + 4), now=clock.now)

    assert rack_score(table)["rack"]["candidates"] == [first.key, second.key]
    ok(confirm_shot(table, pocketed=(1,), replay=first.key))
    assert rack_score(table)["rack"]["candidates"] == [second.key]
    ok(confirm_shot(table, first=2, pocketed=(2,), replay=second.key))
    assert [shot["result"]["replay"] for shot in rack_score(table)["rack"]["history"]] == [
        first.key,
        second.key,
    ]
    assert rack_score(table)["rack"]["candidates"] == []
    undo_ruling(table)
    assert rack_score(table)["rack"]["candidates"] == [second.key]


def test_players_can_be_added_from_the_free_table(table):
    assert table.view()["players"] == []
    version = table.version

    ana, bor = add_players(table, "Ana", "Bor")
    view = table.view()
    assert view["state"] == "idle"
    assert view["version"] == version + 2
    assert {player["id"] for player in view["players"]} == {ana, bor}
    assert not send(table, "add_tournament_player", name="ana")["ok"]
    ok(send(table, "draw_tournament", kind="8-ball", players=[ana, bor]))
    assert not send(table, "add_tournament_player", name="Cene")["ok"]
    ok(send(table, "new_game"))
    assert not send(table, "add_tournament_player", version=version, name="Cene")["ok"]
    assert table.view()["setup"]["picked"] == []


@pytest.mark.parametrize("entrants", [2, 3, 5, 16])
def test_start_tournament_draws_and_opens_first_match_once(table, store, clock, entrants):
    players = add_players(table, *(f"Player {index}" for index in range(entrants)))
    args = {"kind": "8-ball", "rulebook": WPA_EDITION, "players": players}
    version = table.version
    ok(send(table, "start_tournament", version=version, command_id="start-draw", **args))
    view = table.view()
    game = view["game"]
    opening, *remaining = view["tournament"]["rounds"][0]
    assert view["state"] == "playing"
    assert view["version"] == version + 1
    assert opening["game"] == game["id"]
    assert opening["winner"] is None
    assert [player["id"] for player in game["players"]] == opening["players"]
    assert game["breaker"] == opening["players"][0]
    assert game["rulebook"] == WPA_EDITION
    assert all(match["game"] is None for match in remaining)
    drawn_players = {player for match in [opening, *remaining] for player in match["players"] if player}
    assert drawn_players == set(players)

    ok(send(table, "start_tournament", version=version, command_id="start-draw", **args))
    assert send(table, "start_tournament", version=version, **args)["conflict"]
    assert table.version == version + 1
    assert Table(store, clock=clock).view()["tournament"] == view["tournament"]
    assert not send(table, "add_tournament_player", name="Cene")["ok"]


def test_wpa_tournament_advances_only_when_the_rack_result_is_saved(table):
    ok(send(table, "new_game"))
    players = add_players(table, "Ana", "Bor")
    ok(send(table, "cancel"))
    ok(send(table, "draw_tournament", kind="9-ball", rulebook=WPA_EDITION, players=players))
    first = table.view()["tournament"]["rounds"][0][0]["players"][0]
    ok(send(table, "start_match", match=0, breaker=first))
    ok(confirm_shot(table, pocketed=(9,)))
    assert table.view()["tournament"]["winner"] is None
    ok(ruling(table, "save"))
    assert table.view()["tournament"]["winner"] == first
    assert table.view()["last"]["winner"] == first


def test_a_whole_game_from_the_remote(table, clock):
    view = table.view()
    assert view["state"] == "idle" and view["game"] is None and view["last"] is None
    ok(send(table, "new_game"))
    assert table.view()["setup"] == {"kind": "8-ball", "picked": [], "breaker": None}
    ok(send(table, "kind", kind="9-ball"))
    ana, bor = add_players(table, "Ana", "Bor")  # a new player is picked straight away
    assert table.view()["setup"] == {"kind": "9-ball", "picked": [ana, bor], "breaker": ana}
    ok(send(table, "breaker", player=bor))
    ok(send(table, "start"))
    clock.now += 125
    game = table.view()["game"]
    assert table.state == "playing"
    assert game["kind"] == "9-ball" and game["breaker"] == bor and game["elapsed"] == 125
    assert [p["name"] for p in game["players"]] == ["Ana", "Bor"] and game["today"] == [0, 0]

    clock.now += 475
    ok(send(table, "end", winner=bor))
    view = table.view()
    assert view["state"] == "idle" and view["game"] is None and view["game_over"]
    assert view["last"]["winner"] == bor and view["last"]["duration"] == 600
    assert view["last"]["today"] == [0, 1] and view["last"]["all_time"] == [0, 1]
    clock.now += GAME_OVER_SECONDS
    assert not table.view()["game_over"]  # the screen goes back to the free table


def test_every_change_moves_the_version_on_and_refusals_do_not(table):
    v = table.version
    ok(send(table, "new_game"))
    assert table.version == v + 1
    assert not send(table, "start")["ok"]  # nobody picked yet
    assert not send(table, "kind", kind="darts")["ok"]
    assert table.version == v + 1


def test_a_retried_command_counts_once_and_gets_the_same_answer(table):
    ok(send(table, "new_game"))
    first = send(table, "add_player", command_id="retry-0001", name="Ana")
    again = send(table, "add_player", command_id="retry-0001", name="Ana")
    assert first == {"ok": True} and again == {"ok": True, "repeat": True}
    assert [p["name"] for p in table.view()["players"]] == ["Ana"]
    add_players(table, "Bor")
    v = table.version
    ok(send(table, "start", command_id="start-0001"))
    assert send(table, "start", command_id="start-0001", version=v) == {"ok": True, "repeat": True}
    assert table.state == "playing"


def test_a_retry_after_a_restart_still_counts_once(store, shots, clock):
    table = Table(store, shots, clock=clock)
    ok(send(table, "new_game"))
    ana, bor = add_players(table, "Ana", "Bor")
    ok(send(table, "start"))
    v = table.version
    ok(send(table, "end", command_id="end-0001", winner=ana))
    restarted = Table(store, shots, clock=clock)  # a deploy, while the phone retries its End game
    assert send(restarted, "end", command_id="end-0001", version=v, winner=ana)["repeat"]
    assert restarted.view()["last"]["today"] == [1, 0]


def test_two_end_game_taps_end_the_game_once(table):
    ana, bor = start(table, "Ana", "Bor")
    seen = table.version  # both phones show the game
    ok(send(table, "end", version=seen, winner=ana))
    second = send(table, "end", version=seen, winner=bor)
    assert second == {"ok": False, "conflict": True}
    assert table.view()["last"]["winner"] == ana


@pytest.mark.parametrize(
    ("action", "args"),
    [("start", {}), ("pick", {"player": "first"}), ("breaker", {"player": "first"}), ("cancel", {}),
     ("kind", {"kind": "snooker"})],
)  # fmt: skip
def test_set_up_commands_from_an_out_of_date_view_are_refused(table, action, args):
    ok(send(table, "new_game"))
    ana, _ = add_players(table, "Ana", "Bor")
    old = table.version
    ok(send(table, "kind", kind="9-ball"))  # someone else changed something meanwhile
    args = {k: ana if v == "first" else v for k, v in args.items()}
    assert send(table, action, version=old, **args) == {"ok": False, "conflict": True}
    assert table.view()["setup"]["kind"] == "9-ball" and table.state == "setup"


def test_adding_a_player_is_not_held_up_by_another_phone(table):
    ok(send(table, "new_game"))
    old = table.version
    ok(send(table, "kind", kind="snooker"))
    ok(send(table, "add_player", version=old, name="Ana"))  # typing takes time; the name isn't lost


def test_picking_players(table):
    ok(send(table, "new_game"))
    ana, bor, cene = add_players(table, "Ana", "Bor", "Cene")  # Cene isn't picked: two already
    assert table.view()["setup"]["picked"] == [ana, bor]
    assert send(table, "pick", player=cene) == {
        "ok": False,
        "error": "Two players already. Tap one to take them out first.",
    }
    ok(send(table, "pick", player=ana))  # out
    assert table.view()["setup"] == {"kind": "8-ball", "picked": [bor], "breaker": None}
    ok(send(table, "pick", player=cene))
    assert table.view()["setup"]["picked"] == [bor, cene] and table.view()["setup"]["breaker"] == bor
    assert not send(table, "breaker", player=ana)["ok"]  # not playing
    assert not send(table, "pick", player=999)["ok"]
    assert not send(table, "pick", player=True)["ok"]


def test_names_that_are_taken_or_empty_are_refused(table):
    ok(send(table, "new_game"))
    add_players(table, "Ana")
    assert send(table, "add_player", name="ana") == {"ok": False, "error": "Ana is already a player."}
    assert not send(table, "add_player", name="  ")["ok"]
    assert not send(table, "add_player", name=None)["ok"]


def test_commands_that_dont_fit_the_state_are_refused(table):
    assert send(table, "end", winner=None) == {"ok": False, "error": "No game is on."}
    assert send(table, "start") == {"ok": False, "error": "No game is on."}
    assert send(table, "rematch", breaker=1) == {"ok": False, "error": "No game to play again yet."}
    start(table, "Ana", "Bor")
    assert send(table, "new_game") == {"ok": False, "error": "A game is on."}
    assert not send(table, "end", winner=999)["ok"]


def test_cancel_and_no_result(table):
    ok(send(table, "new_game"))
    ok(send(table, "cancel"))
    assert table.state == "idle"
    start(table, "Ana", "Bor")
    ok(send(table, "end", winner=None))
    last = table.view()["last"]
    assert last["winner"] is None and last["today"] == [0, 0]  # an abandoned game counts for nothing


def test_rematch_keeps_the_players_and_the_game_and_counts_today(table, clock):
    ana, bor = start(table, "Ana", "Bor", kind="9-ball")
    ok(send(table, "end", winner=ana))
    ok(send(table, "rematch", breaker=bor))
    game = table.view()["game"]
    assert game["kind"] == "9-ball" and game["breaker"] == bor and game["today"] == [1, 0]
    ok(send(table, "end", winner=bor))
    clock.now += 60
    ok(send(table, "rematch", breaker=ana))
    assert table.view()["game"]["today"] == [1, 1]
    assert not send(table, "rematch", breaker=ana)["ok"]  # a game is on


def test_a_new_game_starts_with_the_last_kind(table):
    ana, _ = start(table, "Ana", "Bor", kind="snooker")
    ok(send(table, "end", winner=ana))
    ok(send(table, "new_game"))
    assert table.view()["setup"]["kind"] == "snooker"


def test_today_starts_at_midnight(table, clock):
    ana, bor = start(table, "Ana", "Bor")
    ok(send(table, "end", winner=ana))
    clock.now = start_of_day(NOON) + 86400 + 3600  # 1:00 the next day
    ok(send(table, "rematch", breaker=bor))
    view = table.view()
    assert view["game"]["today"] == [0, 0] and view["last"]["all_time"] == [1, 0]


def test_a_game_survives_a_restart(store, shots, clock):
    table = Table(store, shots, clock=clock)
    start(table, "Ana", "Bor")
    restarted = Table(store, shots, clock=clock)
    assert restarted.state == "playing"
    assert restarted.version > 0 and restarted.view()["game"]["players"][0]["name"] == "Ana"


def test_versions_from_before_a_restart_are_never_current(store, shots, clock):
    table = Table(store, shots, clock=clock)
    ok(send(table, "new_game"))
    clock.now += 1
    assert Table(store, shots, clock=clock).version > table.version


def test_replay_and_skip_work_in_any_state_without_a_version(table, shots):
    v = table.version
    assert send(table, "replay", version=0) == {"ok": False, "error": "No shot to replay yet."}
    shots.has_shot = True
    ok(send(table, "replay", version=0))
    ok(send(table, "skip", version=0))
    assert shots.calls == ["replay", "replay", "skip"]
    assert table.version == v  # replays don't change the game


def test_sound_is_off_until_switched_on_and_stays_after_a_restart(table, store, shots, clock):
    assert table.view()["sound"] is False
    v, n = table.version, table.settings
    ok(send(table, "sound", version=0, on=True))  # any state, no version needed
    assert table.view()["sound"] is True and table.view()["settings"] == n + 1
    ok(send(table, "sound", on=True))  # already on: nothing changes
    assert table.settings == n + 1
    assert table.version == v  # the game didn't change, so no other phone's tap is refused for it
    start(table, "Ana", "Bor")
    ok(send(table, "sound", version=0, on=False))
    ok(send(table, "sound", on=True))
    assert Table(store, shots, clock=clock).view()["sound"] is True


def test_a_tap_sent_while_another_phone_switches_the_sound_still_counts(table):
    seen = table.version  # both phones show the set-up
    ok(send(table, "sound", on=True))  # phone B
    ok(send(table, "new_game", version=seen))  # phone A, from the view it had: not a conflict
    assert table.state == "setup"


@pytest.mark.parametrize("on", [None, "yes", 1])
def test_sound_needs_on_or_off(table, on):
    args = {} if on is None else {"on": on}
    assert send(table, "sound", **args) == {"ok": False, "error": "Sound on or off?"}
    assert table.view()["sound"] is False


@pytest.mark.parametrize(
    "command",
    [
        {"action": "new_game"},
        {"id": "short", "action": "new_game"},
        {"id": "command-long-enough", "action": "fly"},
    ],
)
def test_malformed_commands_raise(table, command):
    with pytest.raises(ValueError):
        table.command(command)


def test_a_command_that_fails_while_saving_changes_nothing(table, store, monkeypatch):
    ok(send(table, "new_game"))
    v = table.version

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(store, "save_command", broken)
    with pytest.raises(OSError):
        send(table, "cancel")
    assert table.state == "setup" and table.version == v


# --- the score (0002 step 4)

DETECTOR_NOW = 5000.0  # the shot detector's own clock, unrelated to the table's


def shot(shots: FakeShots, started_ago: float = 3.0, ended_ago: float = 0.0) -> None:
    """The detector reports a shot that started and ended this many seconds ago."""
    shots.listener(Shot(DETECTOR_NOW - started_ago, DETECTOR_NOW - ended_ago), DETECTOR_NOW)


def score(table: Table) -> dict:
    return table.view()["game"]["score"]


def scores(table: Table) -> list[int]:
    return [p["score"] for p in score(table)["players"]]


def test_potted_and_foul_keep_the_score(table):
    ana, bor = start(table, "Ana", "Bor")
    ok(send(table, "pot", player=ana))
    ok(send(table, "pot", player=ana))
    ok(send(table, "foul", player=bor, kind="no_rail"))
    s = score(table)
    assert scores(table) == [2, 0]
    assert [p["fouls"] for p in s["players"]] == [0, 1]
    assert s["players"][1]["foul_kinds"] == {"no_rail": 1}
    assert s["leader"] == ana and s["turn"] == ana  # no shot detected yet: still the breaker
    assert s["last_tap"]["action"] == "foul" and s["last_tap"]["name"] == "Bor"


def test_a_retried_potted_or_foul_counts_once(table):
    ana, bor = start(table, "Ana", "Bor")
    for _ in range(2):
        send(table, "pot", command_id="pot-00000001", player=ana)
        send(table, "foul", command_id="foul-0000001", player=bor)
    assert scores(table) == [1, 0] and score(table)["players"][1]["fouls"] == 1


def test_two_phones_scoring_at_once_both_count(table):
    ana, bor = start(table, "Ana", "Bor")
    seen = table.version  # both phones show the same score
    ok(send(table, "pot", version=seen, player=ana))
    ok(send(table, "pot", version=seen, player=bor))
    assert scores(table) == [1, 1]


@pytest.mark.parametrize("action", ["pot", "foul"])
def test_delayed_scoring_taps_cannot_land_in_a_rematch(table, action):
    ana, bor = start(table, "Ana", "Bor")
    first = table.view()["game"]["id"]
    ok(send(table, "end", winner=ana))
    ok(send(table, "rematch", breaker=bor))

    assert not send(table, action, player=ana, game=first)["ok"]
    assert not send(table, action, player=ana, game=None)["ok"]
    assert scores(table) == [0, 0]
    assert [p["fouls"] for p in score(table)["players"]] == [0, 0]


def test_undo_takes_back_the_tap_it_names_not_a_newer_one(table):
    ana, bor = start(table, "Ana", "Bor")
    ok(send(table, "pot", player=ana))
    shown = score(table)["last_tap"]["id"]  # what one phone shows as the last tap
    ok(send(table, "pot", player=bor))  # someone else's newer tap
    ok(send(table, "undo", tap=shown))
    assert scores(table) == [0, 1]
    assert score(table)["last_tap"]["player"] == bor


def test_undoing_a_tap_twice_does_nothing_the_second_time(table):
    ana, _ = start(table, "Ana", "Bor")
    ok(send(table, "pot", player=ana))
    ok(send(table, "pot", player=ana))
    tap = score(table)["last_tap"]["id"]
    ok(send(table, "undo", tap=tap))
    v = table.version
    assert send(table, "undo", tap=tap) == {"ok": True}  # from a second phone: nothing more to take back
    assert table.version == v and scores(table) == [1, 0]


def test_undo_needs_a_tap_of_this_game(table):
    ana, bor = start(table, "Ana", "Bor")
    ok(send(table, "pot", player=ana))
    old = score(table)["last_tap"]["id"]
    ok(send(table, "end", winner=ana))
    ok(send(table, "rematch", breaker=bor))
    assert send(table, "undo", tap=old) == {"ok": False, "error": "That tap isn't in this game."}
    assert not send(table, "undo", tap=99999)["ok"]
    assert not send(table, "undo", tap=str(old))["ok"]


def test_scoring_needs_a_game_and_one_of_its_players(table):
    assert send(table, "pot", player=1) == {"ok": False, "error": "No game is on."}
    ana, bor = start(table, "Ana", "Bor")
    assert not send(table, "pot", player=ana + bor + 1)["ok"]
    assert not send(table, "pot")["ok"]
    assert not send(table, "foul", player=ana, kind="kicked the table")["ok"]


def test_a_detected_shot_moves_the_turn_on(table, shots):
    ana, bor = start(table, "Ana", "Bor")
    v = table.version
    shot(shots)  # Ana breaks, nothing tapped
    assert table.version == v + 1
    assert score(table)["turn"] == bor and score(table)["shots"] == 1
    ok(send(table, "pot", player=bor))  # a pot keeps the table, even when tapped after the balls stopped
    shot(shots)
    s = score(table)
    assert s["turn"] == bor and s["run"] == 1


def test_a_potted_tapped_while_the_balls_roll_counts_for_that_shot(table, shots, clock):
    ana, _ = start(table, "Ana", "Bor")
    clock.now += 10
    ok(send(table, "pot", player=ana))  # tapped 1 s after the shot started, before it was over
    clock.now += 2
    shot(shots, started_ago=3.0)
    assert score(table)["turn"] == ana


def test_shots_count_only_while_a_game_is_on(table, shots):
    shot(shots)
    ok(send(table, "new_game"))
    v = table.version
    shot(shots)
    assert table.version == v
    ana, _ = add_players(table, "Ana", "Bor")
    ok(send(table, "start"))
    shot(shots, started_ago=60, ended_ago=30)  # balls that moved before the game started
    assert score(table)["shots"] == 0 and score(table)["turn"] == ana


def test_swap_turn_from_an_out_of_date_view_is_refused(table, shots):
    ana, _ = start(table, "Ana", "Bor")
    seen = table.version
    shot(shots)  # the turn passed to Bor after the phone drew Ana at the table
    assert send(table, "swap", version=seen) == {"ok": False, "conflict": True}
    ok(send(table, "swap"))
    s = score(table)
    assert s["turn"] == ana
    assert s["last_tap"]["action"] == "swap" and s["last_tap"]["player"] == ana


def test_a_foul_gets_its_kind_with_a_second_tap(table):
    ana, bor = start(table, "Ana", "Bor")
    ok(send(table, "foul", player=bor))
    tap = score(table)["last_tap"]["id"]
    ok(send(table, "pot", player=ana))  # a newer tap doesn't get in the way
    ok(send(table, "foul_detail", tap=tap, kind="double_hit"))
    assert score(table)["players"][1]["foul_kinds"] == {"double_hit": 1}
    pot = score(table)["last_tap"]["id"]
    assert not send(table, "foul_detail", tap=pot, kind="other")["ok"]
    ok(send(table, "undo", tap=tap))
    assert not send(table, "foul_detail", tap=tap, kind="other")["ok"]


def test_the_view_sends_how_each_kind_is_scored(table):
    rules = table.view()["rules"]
    assert list(rules) == table.view()["kinds"] == ["8-ball", "9-ball", "snooker"]
    assert rules["8-ball"] == {"points": False, "penalties": [], "run": "run", "balls": []}
    snooker = rules["snooker"]
    assert snooker["points"] and snooker["penalties"] == [4, 5, 6, 7] and snooker["run"] == "break"
    # In order, the remote's buttons, with the colour to show them in.
    assert [(b["ball"], b["points"]) for b in snooker["balls"]] == [
        ("red", 1),
        ("yellow", 2),
        ("green", 3),
        ("brown", 4),
        ("blue", 5),
        ("pink", 6),
        ("black", 7),
    ]
    assert all(b["colour"].startswith("#") for b in snooker["balls"])


def test_a_new_kind_of_game_is_one_entry_in_game_kinds(table, shots, monkeypatch):
    # Nothing else knows the kinds by name: one more entry is offered, played, scored, stored and shown.
    gold = BallType("gold", "#d4af37", points=5, count=2, shown="#e0b000")
    kind = GameKind("bar", (CUE_BALL, gold, BallType("grey", "#888888", points=1)), True, (2, 5), "streak")
    monkeypatch.setitem(GAME_KINDS, "bar", kind)
    assert "bar" in table.view()["kinds"]
    assert table.view()["rules"]["bar"] == {
        "points": True,
        "penalties": [2, 5],
        "run": "streak",
        "balls": [  # a light ball gets dark text, and one there are several of a wide button
            {
                "ball": "gold",
                "points": 5,
                "colour": "#e0b000",
                "text": "#000",
                "wide": True,
                "outline": False,
            },
            {
                "ball": "grey",
                "points": 1,
                "colour": "#888888",
                "text": "#fff",
                "wide": False,
                "outline": False,
            },
        ],
    }
    ana, bor = start(table, "Ana", "Bor", kind="bar")
    assert table.view()["game"]["kind"] == "bar"
    assert send(table, "pot", player=ana) == {"ok": False, "error": "Which ball?"}
    assert not send(table, "pot", player=ana, ball="red")["ok"]  # not a ball of this kind
    ok(send(table, "pot", player=ana, ball="gold"))
    ok(send(table, "pot", player=ana, ball="grey"))
    assert scores(table) == [6, 0] and score(table)["run"] == 6  # points, not balls
    ok(send(table, "foul", player=ana))  # the first penalty by default
    assert scores(table) == [6, 2]
    tap = score(table)["last_tap"]["id"]
    ok(send(table, "foul_detail", tap=tap, penalty=5))
    assert scores(table) == [6, 5]
    # Only the penalties listed: 3 lies between them but isn't one.
    assert send(table, "foul_detail", tap=tap, penalty=3) == {
        "ok": False,
        "error": "A foul gives 2 or 5 points.",
    }
    ok(send(table, "end", winner=ana))
    last = table.view()["last"]
    assert last["kind"] == "bar" and last["score"]["leader"] == ana


def test_games_of_a_kind_no_longer_known_still_show(store, shots, clock, monkeypatch):
    # A kind renamed or removed in game_kinds.py while games of it are stored (0004 keeps any kind): the
    # remote and the screen still work, and those games are shown in balls.
    monkeypatch.setitem(GAME_KINDS, "bowls", GameKind("bowls", (CUE_BALL,)))
    table = Table(store, shots, clock=clock)
    ana, bor = start(table, "Ana", "Bor", kind="bowls")
    ok(send(table, "pot", player=ana))
    ok(send(table, "end", winner=ana))
    ok(send(table, "rematch", breaker=bor))
    ok(send(table, "pot", player=bor))
    monkeypatch.delitem(GAME_KINDS, "bowls")

    table = Table(store, shots, clock=clock)  # a restart with the game still going
    assert table.view()["game"]["kind"] == "bowls" and scores(table) == [0, 1]
    ok(send(table, "pot", player=bor))
    ok(send(table, "foul", player=bor))  # no penalties
    assert scores(table) == [0, 2]
    ok(send(table, "end", winner=bor))
    assert table.view()["last"]["kind"] == "bowls" and table.view()["last"]["score"]["leader"] == bor
    assert table.kind() == "8-ball"  # the virtual table expects a set it knows
    assert send(table, "rematch") == {
        "ok": False,
        "error": "bowls isn't played here any more. Start a new game.",
    }
    ok(send(table, "new_game"))
    assert table.view()["setup"]["kind"] == "8-ball"


def test_snooker_scores_points_by_ball_and_penalty(table):
    ana, _ = start(table, "Ana", "Bor", kind="snooker")
    assert send(table, "pot", player=ana) == {"ok": False, "error": "Which ball?"}
    ok(send(table, "pot", player=ana, ball="red"))
    ok(send(table, "pot", player=ana, ball="black"))
    ok(send(table, "foul", player=ana))  # 4 points to Bor unless changed
    assert scores(table) == [8, 4]
    tap = score(table)["last_tap"]["id"]
    ok(send(table, "foul_detail", tap=tap, penalty=7))
    assert scores(table) == [8, 7] and score(table)["last_tap"]["penalty"] == 7
    assert not send(table, "foul_detail", tap=tap, penalty=3)["ok"]
    assert not send(table, "foul", player=ana, penalty=8)["ok"]


def test_the_score_survives_a_restart_and_shows_after_the_game(store, shots, clock):
    table = Table(store, shots, clock=clock)
    _, bor = start(table, "Ana", "Bor")
    ok(send(table, "pot", player=bor))
    shot(shots)
    restarted = Table(store, FakeShots(), clock=clock)
    assert scores(restarted) == [0, 1] and score(restarted)["shots"] == 1
    ok(send(restarted, "end", winner=bor))
    last = restarted.view()["last"]["score"]
    assert [p["score"] for p in last["players"]] == [0, 1] and last["leader"] == bor


def test_the_kind_of_game_on_the_table(store, shots, clock):
    table = Table(store, shots, clock=clock, default_kind="snooker")
    assert table.kind() == "snooker"  # no game yet: the default
    ok(send(table, "new_game"))
    assert table.view()["setup"]["kind"] == "snooker"
    ok(send(table, "kind", kind="9-ball"))
    assert table.kind() == "9-ball"  # being set up
    ana, _ = add_players(table, "Ana", "Bor")
    ok(send(table, "start"))
    assert table.kind() == "9-ball"  # being played
    ok(send(table, "end", winner=ana))
    assert table.kind() == "9-ball"  # the last one played
    with pytest.raises(ValueError, match="unknown kind"):
        Table(store, shots, clock=clock, default_kind="bowls")
