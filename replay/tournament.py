"""Single-elimination draws for one table."""

import random


def draw(kind: str, players: list[int]) -> dict:
    entrants = random.SystemRandom().sample(players, len(players))
    pairs = 1 << ((len(entrants) - 1).bit_length() - 1)
    opening = []
    for index, first in enumerate(entrants[:pairs]):
        opponent = index + pairs
        if opponent < len(entrants):
            opening.append(match(first, entrants[opponent]))
        else:
            opening.append({**match(first), "winner": first})
    return {"kind": kind, "rounds": [opening], "winner": None}


def match(first: int, second: int | None = None) -> dict:
    return {"players": [first, second], "game": None, "winner": None}


def advance(tournament: dict, game_id: int, winner: int | None) -> bool:
    round_matches = tournament["rounds"][-1]
    played = next((pair for pair in round_matches if pair["game"] == game_id), None)
    if played is None:
        return False
    played["winner"] = winner
    if winner is None:
        played["game"] = None
    if all(pair["winner"] is not None for pair in round_matches):
        winners = [pair["winner"] for pair in round_matches]
        if len(winners) == 1:
            tournament["winner"] = winners[0]
        else:
            pairs = zip(winners[::2], winners[1::2], strict=True)
            tournament["rounds"].append([match(first, second) for first, second in pairs])
    return True
