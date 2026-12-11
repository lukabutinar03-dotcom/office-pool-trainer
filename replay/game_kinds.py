"""The kinds of game played on the table, the balls each one uses and how it is scored.

One entry per kind in `GAME_KINDS`. It supplies the remote's game choices and scoring buttons, the foul
penalties, the word for a run ("break" in snooker), and the balls the virtual table expects. Kinds with a
rulebook edition also apply their discipline's rules to confirmed shots.

Each ball has the colour it is made in, which tells the balls apart on the table camera (see layout.py), and
for pool its number and whether it is striped. The colours are the usual ones of a pool or snooker set; the
camera sees them a little differently, so they are matched to the nearest, not exactly. A ball may also have
a colour to show it in on the remote and the screen (`shown`), when that reads better than the camera's.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BallType:
    """One kind of ball in a set: `count` of them (snooker has 15 reds, the others are one of a kind)."""

    name: str  # "cue", "1" to "15", or a snooker colour
    colour: str  # CSS #rrggbb, as made: what the camera is matched against
    number: int | None = None  # printed on the ball (pool)
    stripe: bool = False  # white with a band of `colour` (pool 9 to 15)
    points: int = 0  # what potting it scores; a kind whose balls have points names the ball on every pot
    count: int = 1
    cue: bool = False
    shown: str | None = None  # CSS colour on the remote's buttons and the screen, when not `colour`

    @property
    def shown_colour(self) -> str:
        return self.shown or self.colour

    def button(self) -> dict:
        """How the remote draws this ball's button: its colour, text that reads on it, wide for a ball there
        are several of (snooker's reds, the most potted), and an outline for one too dark to see on the
        page."""
        light = luminance(self.shown_colour)
        return {
            "colour": self.shown_colour,
            "text": "#000" if light > LIGHT else "#fff",
            "wide": self.count > 1,
            "outline": light < DARK,
        }


LIGHT = 0.3  # a ball shown brighter than this (relative luminance, 0-1) gets black text, else white
DARK = 0.03  # a ball shown darker than this gets an outline, so it shows on the remote's dark page


def luminance(colour: str) -> float:
    """The relative luminance (WCAG) of a CSS `#rrggbb` colour, 0 (black) to 1 (white)."""
    linear = []
    for i in (1, 3, 5):
        c = int(colour[i : i + 2], 16) / 255
        linear.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = linear
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@dataclass(frozen=True)
class GameKind:
    """A kind of game: its name as shown and stored, its balls, and how it is scored."""

    name: str
    balls: tuple[BallType, ...]
    points: bool = False  # scored in points (pots and foul penalties), not balls potted
    penalties: tuple[int, ...] = ()  # the points a foul can give the opponent, the first by default; () none
    run: str = "run"  # what the score of one visit to the table is called ("break" in snooker)
    rack_engine: str | None = None  # engine for the optional confirmed-shot rules
    rules_edition: str | None = None  # a named rulebook for confirmed-shot scoring

    def __post_init__(self) -> None:
        # A kind scored in points names the ball on every pot, so each ball but the cue ball needs points;
        # a kind scored in balls counts every pot as one, so points on its balls would only mislead.
        if self.points and any(b.points <= 0 for b in self.balls if not b.cue):
            raise ValueError(f"{self.name}: scored in points, so every ball but the cue ball needs points")
        if not self.points and any(b.points for b in self.balls):
            raise ValueError(f"{self.name}: scored in balls, so its balls have no points")
        if any(p <= 0 for p in self.penalties):
            raise ValueError(f"{self.name}: a foul's penalty is more than 0 points")

    @property
    def ball_count(self) -> int:
        """How many balls a full set has, the cue ball included."""
        return sum(b.count for b in self.balls)

    @property
    def pot_balls(self) -> tuple[BallType, ...]:
        """The balls a pot is for, in the order of the remote's buttons, when a pot names its ball (the balls
        with points); () when every pot counts one ball (pool)."""
        return tuple(b for b in self.balls if b.points)

    def pot_ball(self, name: object) -> BallType | None:
        """The ball of `pot_balls` called `name`, or None."""
        return next((b for b in self.pot_balls if b.name == name), None)

    def rules(self) -> dict:
        """What the remote and the screen need to know about this kind, as JSON."""
        return {
            "points": self.points,
            "penalties": list(self.penalties),
            "run": self.run,
            "balls": [{"ball": b.name, "points": b.points, **b.button()} for b in self.pot_balls],
        }


CUE_BALL = BallType("cue", "#f4f2ea", cue=True)

# The colours of pool balls 1 to 8; 9 to 15 are the stripes of 1 to 7.
POOL_COLOURS = {
    1: "#f2c200",  # yellow
    2: "#1f4fbf",  # blue
    3: "#d8262c",  # red
    4: "#5b2b8c",  # purple
    5: "#f07a1a",  # orange
    6: "#1d8a4a",  # green
    7: "#7a1f24",  # maroon
    8: "#151515",  # black
}


def pool_ball(number: int) -> BallType:
    stripe = number > 8
    return BallType(str(number), POOL_COLOURS[number - 8 if stripe else number], number=number, stripe=stripe)


WPA_EDITION = "2026-10-21"

GAME_KINDS: dict[str, GameKind] = {
    kind.name: kind
    for kind in (
        GameKind(
            "8-ball",
            (CUE_BALL, *(pool_ball(n) for n in range(1, 16))),
            rack_engine="eight_ball",
            rules_edition=WPA_EDITION,
        ),
        GameKind(
            "9-ball",
            (CUE_BALL, *(pool_ball(n) for n in range(1, 10))),
            rack_engine="nine_ball",
            rules_edition=WPA_EDITION,
        ),
        GameKind(
            "snooker",
            (
                CUE_BALL,
                BallType("red", "#c81e1e", points=1, count=15, shown="#c0262d"),
                BallType("yellow", "#f2c200", points=2, shown="#e9c822"),
                BallType("green", "#1d8a4a", points=3, shown="#1f7a3a"),
                BallType("brown", "#6b3d1f", points=4, shown="#7a4a24"),
                BallType("blue", "#1f4fbf", points=5, shown="#2457c5"),
                BallType("pink", "#f08cb4", points=6, shown="#e98bb0"),
                BallType("black", "#151515", points=7, shown="#111111"),
            ),
            points=True,
            penalties=(4, 5, 6, 7),
            run="break",
        ),
    )
}

KINDS = tuple(GAME_KINDS)  # the order the remote offers them in; the first is the default


def game_kind(name: str) -> GameKind:
    """The kind of game called `name`. A game stored under a kind this app doesn't know (one renamed or
    removed here since) gets a plain kind of that name: scored in balls, with no foul penalties, and no balls
    for the virtual table to expect. So old games still show, and can't break the remote or the screen."""
    return GAME_KINDS.get(name) or GameKind(name, ())
