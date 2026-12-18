// Tests for Effects.changes (replay/static/effects.js): which sounds and animations each status change sets off.
// Run with `node tests/js/test_effects.js` (CI does). It needs no packages, and runs in a browser console too,
// after effects.js is loaded on the page.
"use strict";

// In Node it is loaded here; in a browser it is the page's own `Effects`.
const effects = typeof require === "function" ? require("../../replay/static/effects.js") : Effects;

// --- statuses as /api/status sends them, with only what changes() reads

const ANA = 1;
const BOR = 2;
const SNOOKER_BALLS = [
  { ball: "red", points: 1, colour: "#c0262d" },
  { ball: "black", points: 7, colour: "#111111" },
];

function game({ id = 7, scores = [0, 0], turn = ANA, tap = null } = {}) {
  return {
    id,
    kind: "snooker",
    players: [
      { id: ANA, name: "Ana" },
      { id: BOR, name: "Bor" },
    ],
    score: {
      players: [
        { id: ANA, score: scores[0] },
        { id: BOR, score: scores[1] },
      ],
      turn,
      last_tap: tap,
    },
  };
}

function tap(id, action, player, ball = null) {
  return { id, action, player, ball };
}

function status({ started = "run-1", replay = null, playing = null, last = null, gameOver = false, sound = true } = {}) {
  return {
    started,
    shots: { replay },
    table: {
      state: playing ? "playing" : "idle",
      game: playing,
      last,
      game_over: gameOver,
      sound,
      rules: { snooker: { points: true, penalties: [4, 5, 6, 7], run: "break", balls: SNOOKER_BALLS } },
    },
  };
}

// --- a tiny test runner: Node's own would not run in a browser

let failed = 0;

function check(name, actual, expected) {
  const got = JSON.stringify(actual);
  const want = JSON.stringify(expected);
  if (got === want) {
    console.log(`ok    ${name}`);
  } else {
    failed++;
    console.error(`FAIL  ${name}\n      got      ${got}\n      expected ${want}`);
  }
}

const types = (events) => events.map((e) => e.type);

// --- the tests

const unscored = { ...game(), score: null };
check("winner-only play shows replays without scoring effects", effects.changes(
  status({ playing: unscored }),
  status({ playing: unscored, replay: { started_at: 20 } }),
), [{ type: "replay" }]);

check("nothing on the first status", effects.changes(null, status()), []);
check(
  "nothing across a server restart",
  effects.changes(status({ started: "run-1", sound: false }), status({ started: "run-2", sound: true })),
  [],
);
check("nothing when nothing changed", effects.changes(status({ playing: game() }), status({ playing: game() })), []);

function rackStatus(lastEvent) {
  const playing = game();
  playing.score.rack = { last_event: lastEvent };
  return status({ playing });
}

const rackShot = { id: 1, action: "shot", player: BOR, potted: [8], foul: "cue_ball" };
const rackChoice = { id: 2, action: "choice", player: ANA, potted: [], foul: null };
check("rack pots and fouls use the recorded shooter", effects.changes(rackStatus(null), rackStatus(rackShot)), [
  { type: "pot", side: 1 },
  { type: "foul", side: 1 },
]);
check("an unchanged rack shot stays quiet", effects.changes(rackStatus(rackShot), rackStatus(rackShot)), []);
check("a break choice stays quiet", effects.changes(rackStatus(rackShot), rackStatus(rackChoice)), []);
check("undo a break choice without replaying the shot effects",
  effects.changes(rackStatus(rackChoice), rackStatus(rackShot)), []);

check(
  "a pot: the tap, and the score going up",
  effects.changes(
    status({ playing: game({ tap: tap(4, "foul", BOR) }) }),
    status({ playing: game({ scores: [1, 0], tap: tap(5, "pot", ANA) }) }),
  ),
  [
    { type: "pot", side: 0, ball: null },
    { type: "score", side: 0, from: 0, to: 1 },
  ],
);
check(
  "the first pot of a game",
  types(effects.changes(status({ playing: game() }), status({ playing: game({ scores: [1, 0], tap: tap(1, "pot", ANA) }) }))),
  ["pot", "score"],
);
check(
  "a snooker black pot names the ball, with its points and colour from the status",
  effects.changes(
    status({ playing: game({ scores: [3, 0] }) }),
    status({ playing: game({ scores: [10, 0], tap: tap(2, "pot", ANA, "black") }) }),
  ),
  [
    { type: "pot", side: 0, ball: "black", points: 7, colour: "#111111" },
    { type: "score", side: 0, from: 3, to: 10 },
  ],
);
check(
  "a snooker foul: the foul, 4 points to the other player, and the table to them",
  effects.changes(
    status({ playing: game({ turn: ANA }) }),
    status({ playing: game({ scores: [0, 4], turn: BOR, tap: tap(3, "foul", ANA) }) }),
  ),
  [
    { type: "foul", side: 0, ball: null },
    { type: "score", side: 1, from: 0, to: 4 },
    { type: "turn", side: 1 },
  ],
);
check(
  "undo plays nothing: the last tap goes back to an older one",
  effects.changes(
    status({ playing: game({ scores: [2, 0], tap: tap(6, "pot", ANA) }) }),
    status({ playing: game({ scores: [1, 0], tap: tap(5, "pot", ANA) }) }),
  ),
  [],
);
check(
  "undoing the only tap plays nothing",
  effects.changes(status({ playing: game({ scores: [1, 0], tap: tap(1, "pot", ANA) }) }), status({ playing: game() })),
  [],
);
check(
  "swap turn only moves the turn",
  effects.changes(
    status({ playing: game({ turn: ANA }) }),
    status({ playing: game({ turn: BOR, tap: tap(8, "swap", BOR) }) }),
  ),
  [{ type: "turn", side: 1 }],
);
check(
  "a new game (rematch) is not compared with the last one",
  effects.changes(
    status({ playing: game({ id: 7, scores: [5, 2], tap: tap(9, "pot", ANA) }) }),
    status({ playing: game({ id: 8, turn: BOR, tap: tap(10, "pot", BOR), scores: [0, 1] }) }),
  ),
  [],
);

const won = (winner, id = 7) => ({ id, winner });
check(
  "a game won",
  effects.changes(status({ playing: game() }), status({ last: won(ANA), gameOver: true })),
  [{ type: "win" }],
);
check(
  "a game ended with no result is not celebrated",
  effects.changes(status({ playing: game() }), status({ last: won(null), gameOver: true })),
  [],
);
check(
  "an older game's result is not celebrated",
  effects.changes(status({ playing: game({ id: 7 }) }), status({ last: won(ANA, 6), gameOver: true })),
  [],
);
check(
  "a result after the game-over time is not celebrated",
  effects.changes(status({ playing: game() }), status({ last: won(ANA), gameOver: false })),
  [],
);
check(
  "nothing while the result stays up",
  effects.changes(status({ last: won(ANA), gameOver: true }), status({ last: won(ANA), gameOver: true })),
  [],
);

const replay = (shot, position, started_at = shot) => ({ shot, position, duration: 4, started_at });
check("a replay starts", types(effects.changes(status(), status({ replay: replay(3, 0.1) }))), ["replay"]);
check(
  "a replay going on is not a new one",
  effects.changes(status({ replay: replay(3, 0.1) }), status({ replay: replay(3, 0.4) })),
  [],
);
check(
  "the next shot's replay straight after",
  types(effects.changes(status({ replay: replay(3, 3.9) }), status({ replay: replay(4, 0.1) }))),
  ["replay"],
);
check(
  "Replay last shot during its own replay starts it again",
  types(effects.changes(status({ replay: replay(3, 0.1) }), status({ replay: replay(3, 0.1, 4) }))),
  ["replay"],
);
check("a replay ending is nothing", effects.changes(status({ replay: replay(3, 3.9) }), status()), []);

check(
  "sound switched on",
  types(effects.changes(status({ sound: false }), status({ sound: true }))),
  ["sound-on"],
);
check("sound switched off is quiet", effects.changes(status({ sound: true }), status({ sound: false })), []);
check("sound staying on is nothing", effects.changes(status({ sound: true }), status({ sound: true })), []);

if (failed) {
  const message = `${failed} test(s) failed`;
  if (typeof process === "object") {
    console.error(message);
    process.exit(1);
  }
  throw new Error(message);
}
console.log("all passed");
