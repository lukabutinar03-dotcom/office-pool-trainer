// Table screen: asks the server what each camera is doing and shows the right stream with its caption.
// By default it shows the table live and, when the server reports that a shot has ended, plays the shot back
// (the `shot` streams, in step on every camera), then returns to live by itself. The fixed delay of stage 1
// (key d) and live only (key l) are still there. The virtual table (key v) draws the cloth and the balls the
// app finds instead of the picture, to check that every ball is found. NO SIGNAL when a camera is gone. After a deploy the server
// restarts; the page reconnects and reloads itself so new page code is picked up.
// Under the table, the strip shows what the table is doing (games.py): a QR code for the phone remote while
// it is free, the game being set up, the players and today's tally during a game, and the result after it.
// What just happened (a pot, a foul, a replay, a win) gets a short animation, and a sound if the remote's
// sound switch is on (effects.js).
"use strict";

const POLL_MS = 250; // a replay starts at most this long after the server found the shot

// view: "shots" (live, and every shot replayed), "delay" (everything `delay` seconds late), "live" or
// "virtual" (the virtual table).
const mode = { view: "shots", inset: true };
let started = null; // server run id from /api/status
let last = null; // last status, to redraw at once on a key press

const $ = (sel) => document.querySelector(sel);
const panels = {
  main: $("#main"),
  inset: $("#inset"),
  side: $("#side"),
};
const progress = $("#progress");
const savedDialog = $("#saved-replays");

// What one panel shows for one feed: a stream view or a message, and a caption.
function feedPanel(feed, status, name) {
  const prefix = name === "stroke" ? "STROKE  " : "";
  const replay = shotReplay(status);
  if (replay && replay.saved_feeds) {
    return replay.saved_feeds.includes(name)
      ? { view: "saved", caption: `${prefix}SAVED REPLAY #${replay.shot}`, color: "replay" }
      : { view: null, caption: "" };
  }
  if (!feed || !feed.connected) {
    return { view: null, message: "No camera signal", caption: prefix.trim(), color: "muted" };
  }
  if (mode.view === "delay") {
    const delay = status.delay;
    if (feed.replay_ready) {
      return { view: "replay", caption: `${prefix}REPLAY -${delay} s`, color: "replay" };
    }
    const remaining = Math.max(1, Math.ceil(delay - feed.buffered));
    // The replay stream sends the live picture until the buffer is full, then switches by itself.
    return { view: "replay", caption: `${prefix}LIVE - replay starts in ${remaining} s`, color: "live" };
  }
  if (replay) {
    const pockets = name === "table" ? replay.pocket_events || [] : [];
    const pots = pockets.filter((event) => event.kind === "pot").length;
    const detail = [
      pots ? `Likely ${pots === 1 ? "pot" : `${pots} pots`}` : "",
      pockets.some((event) => event.kind === "scratch") ? "Likely scratch" : "",
      pockets.some((event) => event.kind === "unknown") ? "Possible pocketed ball" : "",
    ].filter(Boolean);
    return { view: "shot", caption: [`${prefix}REPLAY  shot ${replay.shot}`, ...detail].join(" · "), color: "replay" };
  }
  return { view: "live", caption: `${prefix}LIVE`, color: "live" };
}

// The shot being replayed, or null.
function shotReplay(status) {
  return mode.view === "shots" ? status.shots.replay : null;
}

function setStream(img, url) {
  if (url === null) {
    if (img.hasAttribute("src")) img.removeAttribute("src"); // closes the stream
  } else if (img.getAttribute("src") !== url) {
    img.src = url;
  }
}

function streamUrl(name, view, slot) {
  // The run id makes the browser open a fresh stream after the server restarts. The slot keeps two pictures
  // of the same stream (main and inset, while switching) from sharing one download.
  return view ? `/stream/${name}/${view}?run=${started}&in=${slot}` : null;
}

function show(el, name, p) {
  setStream(el.querySelector(":scope > img"), streamUrl(name, p.view, el.id));
  const message = el.querySelector(":scope > .message");
  if (message) message.textContent = p.message || "";
  const caption = el.querySelector(":scope > .caption");
  if (caption.textContent !== p.caption) caption.textContent = p.caption;
  caption.dataset.color = p.color;
}

function render(status) {
  const { feeds } = status;
  const replay = shotReplay(status);
  const main = mode.view === "virtual" ? virtualPanel(feeds.table) : feedPanel(feeds.table, status, "table");
  show(panels.main, "table", main);
  virtual.hidden = mode.view !== "virtual";

  const hasStroke = replay?.saved_feeds ? replay.saved_feeds.includes("stroke") : "stroke" in feeds;
  panels.side.hidden = !hasStroke;
  show(panels.side, "stroke", hasStroke ? feedPanel(feeds.stroke, status, "stroke") : { view: null, caption: "" });

  // In fixed delay the table always shows the past, so a live corner lets players line up the next shot. A
  // shot replay is short and the players watch it, so it gets the whole picture.
  const inset = mode.view === "delay" && mode.inset && feeds.table.connected && main.color === "replay";
  panels.inset.hidden = !inset;
  show(panels.inset, "table", inset ? { view: "live", caption: "LIVE", color: "live" } : { view: null, caption: "" });

  showProgress(main.color === "replay" ? shotReplay(status) : null);
  renderStrip(status);
  updateControls();
}

// --- The virtual table: the cloth and the balls the app finds on the table camera (/api/layout, see
// layout.py), drawn plainly, so a glance shows whether every ball is found. Asked for twice a second while
// it is shown, so balls show up as they are set on the table.

const LAYOUT_MS = 500;
const SVG = "http://www.w3.org/2000/svg";
const virtual = $("#virtual");
let layout = null; // the last answer from /api/layout, null while not shown or not known
let layoutRunning = false;

// What the caption says: the kind of game and how many of its balls were found and told apart. Green when
// every ball of the set is there and known, orange when not (balls not found are shown in the bottom rail).
function virtualPanel(feed) {
  const caption = "VIRTUAL TABLE";
  if (!feed || !feed.connected) return { view: null, message: "NO SIGNAL", caption, color: "muted" };
  if (!layout || !layout.connected) return { view: null, message: "", caption, color: "muted" };
  if (!layout.cloth) return { view: null, message: "Table not found", caption, color: "muted" };
  const found = layout.balls.length;
  if (!layout.game) {
    return { view: null, message: "", caption: `${caption}  ${found} ball${found === 1 ? "" : "s"} found`, color: "live" };
  }
  const unknown = layout.balls.filter((b) => b.ball === null).length;
  const all = layout.game.ball_count;
  const parts = [`${caption} · ${layout.game.name}`, `${found} of ${all} found`];
  if (unknown) parts.push(`${unknown} not recognised`);
  const complete = layout.missing.length === 0 && unknown === 0;
  return { view: null, message: "", caption: parts.join("   "), color: complete ? "live" : "replay" };
}

async function layoutLoop() {
  if (layoutRunning) return;
  layoutRunning = true;
  while (mode.view === "virtual") {
    try {
      const response = await fetch("/api/layout", { cache: "no-store" });
      if (!response.ok) throw new Error(`status ${response.status}`);
      layout = await response.json();
    } catch {
      layout = null;
    }
    drawLayout();
    if (last && !offline) render(last); // offline, goOffline() has closed the streams: keep them closed
    await new Promise((resolve) => setTimeout(resolve, LAYOUT_MS));
  }
  layout = null;
  drawLayout();
  layoutRunning = false;
}

function shape(tag, attrs, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
  node.append(...children);
  return node;
}

// Numbered balls get more room for their labels and stripes. Snooker balls are identified by colour,
// so they can be drawn closer to their measured size.
const BALL_SCALE = { numbered: 1.65, plain: 1.2 }; // times the measured width
const BALL_LEAST = { numbered: 0.033, plain: 0.024 }; // minimum diameter as a share of the table's length

// Moves the balls' drawn centres apart until no two overlap (balls drawn bigger than they are would cover
// their neighbours in a rack), and keeps them on the cloth. A few rounds of pushing each pair apart.
function spreadOut(points, radius, box) {
  const [x, y, w, h] = box;
  const p = points.map(([px, py]) => [px, py]);
  for (let round = 0; round < 30; round++) {
    let moved = false;
    for (let i = 0; i < p.length; i++) {
      for (let j = i + 1; j < p.length; j++) {
        let dx = p[j][0] - p[i][0];
        let dy = p[j][1] - p[i][1];
        let d = Math.hypot(dx, dy);
        if (d >= 2 * radius) continue;
        if (d < 1e-6) [dx, dy, d] = [1, 0, 1]; // on the same spot: side by side
        const push = (2 * radius - d) / 2;
        p[i][0] -= (dx / d) * push;
        p[i][1] -= (dy / d) * push;
        p[j][0] += (dx / d) * push;
        p[j][1] += (dy / d) * push;
        moved = true;
      }
    }
    for (const q of p) {
      q[0] = Math.min(x + w - radius, Math.max(x + radius, q[0]));
      q[1] = Math.min(y + h - radius, Math.max(y + radius, q[1]));
    }
    if (!moved) break;
  }
  return p;
}

// One ball, as in a real set: solid, or white with a band of colour (pool 9 to 15), a white disc with its
// number (pool), plain (snooker, the cue ball). A ball not told apart gets the colour it was seen in and a
// "?" in a dashed ring. `label` replaces the number (the count of a kind of ball, in the rail).
function ballShape(cx, cy, r, type, seen, id, label = null) {
  const g = shape("g", {});
  const colour = type ? type.colour : seen;
  if (type && type.stripe) {
    const clip = `stripe-${id}`;
    g.append(
      shape("clipPath", { id: clip }, shape("circle", { cx, cy, r })),
      shape("circle", { cx, cy, r, fill: "#f4f2ea" }),
      shape("rect", { x: cx - r, y: cy - r * 0.55, width: 2 * r, height: r * 1.1, fill: colour, "clip-path": `url(#${clip})` }),
    );
  } else {
    g.append(shape("circle", { cx, cy, r, fill: colour }));
  }
  g.append(shape("circle", { cx, cy, r, fill: "none", stroke: "rgb(0 0 0 / 0.55)", "stroke-width": r * 0.08 }));
  const text = label ?? (type ? (type.number === null ? null : String(type.number)) : "?");
  if (text !== null) {
    g.append(
      shape("circle", { cx, cy, r: r * 0.52, fill: "#fff" }),
      shape(
        "text",
        { x: cx, y: cy, "font-size": r * (text.length > 1 ? 0.62 : 0.72), "font-weight": 700, fill: "#111", "text-anchor": "middle", "dominant-baseline": "central" },
        text,
      ),
    );
  }
  if (!type) {
    g.append(shape("circle", { cx, cy, r: r * 1.12, fill: "none", stroke: "rgb(255 170 0)", "stroke-width": r * 0.1, "stroke-dasharray": `${r * 0.3} ${r * 0.2}` }));
  }
  g.append(shape("circle", { cx: cx - r * 0.42, cy: cy - r * 0.42, r: r * 0.16, fill: "rgb(255 255 255 / 0.6)" }));
  return g;
}

// Draw a rectangular playing surface once the table is locked so its rails and pockets line up.
// Until then, show the outline as found in the camera picture.
// The balls of the set not found wait in a tray under the table, faded. In the detector's small-picture pixels;
// the viewBox scales it to the panel.
function drawLayout() {
  const svg = virtual.querySelector("svg");
  if (!layout || !layout.cloth) {
    svg.replaceChildren();
    return;
  }
  const [x, y, w, h] = layout.cloth.box;
  const length = Math.max(w, h);
  const rail = 0.08 * length;
  const numbered = !layout.game || Object.values(layout.game.balls).some((t) => t.number !== null);
  const size = numbered ? "numbered" : "plain";
  const r = Math.max(BALL_SCALE[size] * (layout.ball_width || 0), BALL_LEAST[size] * length) / 2;
  // The balls not found: one of each, with how many when more than one (snooker's reds).
  const counts = new Map();
  for (const name of layout.missing || []) counts.set(name, (counts.get(name) || 0) + 1);
  const tray = [...counts];
  const rr = r * 0.9;
  const trayHeight = tray.length ? 3 * rr : 0;
  svg.setAttribute("viewBox", `${x - rail} ${y - rail} ${w + 2 * rail} ${h + 2 * rail + trayHeight}`);
  const clothStyle = {
    fill: layout.cloth.colour,
    stroke: "rgb(255 255 255 / 0.35)",
    "stroke-width": length * 0.003,
  };
  const cloth = layout.locked
    ? shape("rect", { x, y, width: w, height: h, ...clothStyle })
    : shape("polygon", {
        points: layout.cloth.outline.map((p) => p.join(",")).join(" "),
        ...clothStyle,
      });
  const parts = [
    shape("rect", { x: x - rail, y: y - rail, width: w + 2 * rail, height: h + 2 * rail, rx: rail / 2, fill: "#4a2e1a" }),
    cloth,
  ];
  // Pockets in the corners and halfway along the long sides.
  const middles = w >= h ? [[x + w / 2, y], [x + w / 2, y + h]] : [[x, y + h / 2], [x + w, y + h / 2]];
  for (const [px, py] of [[x, y], [x + w, y], [x, y + h], [x + w, y + h], ...middles]) {
    parts.push(shape("circle", { cx: px, cy: py, r: rail * 0.45, fill: "#050505" }));
  }
  const types = layout.game ? layout.game.balls : {};
  const centres = spreadOut(layout.balls.map((b) => [b.x, b.y]), r, layout.cloth.box);
  layout.balls.forEach((b, i) => {
    const [cx, cy] = centres[i];
    parts.push(ballShape(cx, cy, r, b.ball === null ? null : types[b.ball], b.colour, `on-${i}`));
  });
  const step = Math.min(2.3 * rr, (w + 2 * rail) / Math.max(1, tray.length));
  const trayY = y + h + rail + 1.6 * rr;
  tray.forEach(([name, n], i) => {
    const cx = x + w / 2 + (i - (tray.length - 1) / 2) * step;
    const ball = ballShape(cx, trayY, rr, types[name], null, `missing-${i}`, n > 1 ? `×${n}` : null);
    ball.setAttribute("opacity", "0.55");
    parts.push(ball);
  });
  svg.replaceChildren(...parts);
}

// --- The strip under the table. Rebuilt only when what it shows changes; the game clock ticks on its own.

const strip = $("#strip");
let stripKey = null;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  for (const child of children) if (child !== null && child !== undefined) node.append(child);
  return node;
}

function minutes(seconds) {
  const m = Math.floor(seconds / 60);
  const s = String(Math.floor(seconds % 60)).padStart(2, "0");
  return `${m}:${s}`;
}

function qr(cls = "qr") {
  return el("img", { className: cls, src: `/qr.svg?run=${started}`, alt: "QR code for the remote" });
}

function remoteNote(status) {
  // Phones can't open localhost: say how to fix it instead of showing a code that leads nowhere.
  return status.remote_url.includes("//localhost") ? "Remote only on this PC (start the app with --host 0.0.0.0)" : null;
}

// A player's box: name and a line under it, and during a game the score on the side nearest the middle and a
// green edge while they are at the table.
function playerBox(name, meta, { right = false, score = null, turn = false } = {}) {
  const cls = ["player", right ? "right" : "", name ? "" : "empty", turn ? "turn" : ""].filter(Boolean).join(" ");
  const box = el("div", { className: cls });
  const text = el(
    "div",
    { className: "text" },
    el("p", { className: "name", textContent: name || "…" }),
    turn ? el("p", { className: "turn-label", textContent: "At the table" }) : null,
    meta ? el("p", { className: "meta", textContent: meta }) : null,
  );
  box.append(text);
  if (score !== null) box.append(el("p", { className: "score", textContent: String(score) }));
  return box;
}

function middle(kind, tally, clockText, lastTap = null) {
  return el(
    "div",
    { className: "middle" },
    el("p", { className: "kind", textContent: kind }),
    tally ? el("p", { className: "tally", textContent: tally }) : null,
    el("p", { className: "clock", textContent: clockText }),
    lastTap ? el("p", { className: "tap", textContent: lastTap }) : null,
  );
}

const FOUL_KINDS = {
  cue_ball: "cue ball in",
  no_rail: "no rail",
  wrong_ball: "wrong ball first",
  double_hit: "double hit",
  off_table: "object ball driven off the table",
  other: "other",
};

// The last tap, which Undo on a remote would take back (0003 point 1).
function tapText(tap) {
  if (!tap) return null;
  if (tap.action === "swap") return `Last: table to ${tap.name}`;
  if (tap.action === "pot") return `Last: ${tap.name} potted${tap.ball ? ` the ${tap.ball}` : ""}`;
  return `Last: foul by ${tap.name}${tap.kind ? `, ${FOUL_KINDS[tap.kind]}` : ""}`;
}

// The line under a player's name during a game: at the table with the run (called as the kind's rules say:
// a break in snooker), and fouls.
function scoreMeta(g, i, rules) {
  const s = g.score;
  const p = s.players[i];
  const parts = [];
  const group = s.rack?.groups?.[p.id];
  if (group) {
    const { remaining } = s.rack.group_balls.find((entry) => entry.group === group);
    parts.push(`${group === "solids" ? "Solids" : "Stripes"} · ${remaining.join(", ") || "cleared"}`);
  }
  if (s.turn === p.id && s.run) parts.push(`${rules?.run || "run"} ${s.run}`);
  if (p.fouls) parts.push(`${p.fouls} foul${p.fouls === 1 ? "" : "s"}`);
  if (p.consecutive === 2) parts.push("on two fouls");
  return parts.join(" · ");
}

function nineBallRackStatus(g) {
  const rack = g.score.rack;
  const last = rack.history.at(-1);
  if (rack.winner) return `${g.players.find((p) => p.id === rack.winner).name} wins the rack · ${last.text}`;
  const parts = [];
  if (last?.spot_nine) parts.push("Spot the 9-ball");
  if (rack.push_choice) parts.push("Choose who shoots after the push-out");
  else if (rack.push_declared) parts.push("Push-out declared");
  else parts.push(`First contact · ${rack.target}-ball`);
  if (rack.ball_in_hand) parts.push(rack.ball_in_hand === "head_string" ? "Ball in hand above head string" : "Ball in hand");
  return parts.join(" · ");
}

// A small QR code at the end of the strip during a game, so others can join in on their phones.
function remoteBox() {
  return el("div", { className: "remote" }, qr(), el("p", { textContent: "Scan for remote" }));
}

function gameLabel(game) {
  return game.rulebook ? `WPA ${game.kind}` : game.kind;
}

function freeStrip(t, status) {
  const localOnly = remoteNote(status);
  const join = localOnly || "Scan the QR code or open ";
  const address = localOnly ? null : el("b", { className: "remote-address", textContent: status.remote_url });
  const sub = el("p", { className: "sub" }, join, address);
  const text = el("div", {}, el("p", { className: "big", textContent: "Table's free" }), sub);
  const last = t.last;
  if (last) {
    const [a, b] = last.players;
    const winner = last.players.find((p) => p.id === last.winner);
    const result = winner
      ? `${winner.name} beat ${winner.id === a.id ? b.name : a.name}`
      : `${a.name} vs ${b.name}, no result`;
    text.append(
      el("p", { className: "sub" }, "Last game ", el("b", { textContent: result }), ` · ${gameLabel(last)} · ${minutes(last.duration)}`),
    );
  }
  return el("div", { className: "free" }, localOnly ? null : qr(), text);
}

function setupStrip(t) {
  const s = t.setup;
  const name = (id) => (t.players.find((p) => p.id === id) || {}).name;
  const meta = (id) => (id !== undefined && id === s.breaker ? "breaks" : null);
  return el(
    "div",
    { className: "game" },
    playerBox(name(s.picked[0]), meta(s.picked[0])),
    middle(`New game · ${gameLabel(s)}`, null, "Choose on the remote"),
    playerBox(name(s.picked[1]), meta(s.picked[1]), { right: true }),
    remoteBox(),
  );
}

function playingStrip(t) {
  const g = t.game;
  const [a, b] = g.players;
  const s = g.score;
  const rack = s?.rack;
  const box = (p, i) =>
    playerBox(p.name, s ? scoreMeta(g, i, t.rules?.[g.kind]) : null, {
      right: i === 1, score: s?.players[i].score ?? null, turn: s?.turn === p.id && (!rack || rack.winner === null),
    });
  const detail = g.result_only
    ? `${g.detected_shots} ${g.detected_shots === 1 ? "shot" : "shots"} detected`
    : rack ? rackStatus(g, rack) : tapText(s.last_tap);
  // With the scores either side, today's tally is smaller so it doesn't read as a third score.
  const clock = middle(gameLabel(g), `today ${g.today[0]} – ${g.today[1]}`, minutes(g.elapsed), detail);
  clock.querySelector(".tally").classList.add("small");
  clock.querySelector(".clock").dataset.clock = "game";
  return el("div", { className: "game" }, box(a, 0), clock, box(b, 1), remoteBox());
}

function rackStatus(game, rack) {
  if (game.kind === "9-ball") return nineBallRackStatus(game);
  if (rack.winner !== null) return `${game.players.find((p) => p.id === rack.winner).name} won the rack`;
  if (rack.choices.length) return rack.notice;
  if (rack.breaking) return "Break · ball in hand above the Head String";
  if (rack.placement === "anywhere") return "Ball in hand anywhere";
  if (rack.placement === "head_string") {
    return [rack.notice, "Ball in hand above the Head String"].filter(Boolean).join(" ");
  }
  if (rack.notice) return rack.notice;
  return Object.keys(rack.groups).length ? null : "Open table";
}

function overStrip(t) {
  const last = t.last;
  const [a, b] = last.players;
  const winner = last.players.find((p) => p.id === last.winner);
  const loser = winner && (winner.id === a.id ? b : a);
  const tally = (pair) => (winner && winner.id === b.id ? `${pair[1]} – ${pair[0]}` : `${pair[0]} – ${pair[1]}`);
  const stats = last.score ? [
    " · score ",
    el("b", { textContent: tally(last.score.players.map((p) => p.score ?? "–")) }),
    " · fouls ",
    el("b", { textContent: tally(last.score.players.map((p) => p.fouls)) }),
  ] : [];
  return el(
    "div",
    { className: "over" },
    el("p", { className: "k", textContent: `Game over · ${gameLabel(last)}` }),
    el("p", { className: "who", textContent: winner ? `${winner.name} wins` : "No result" }),
    el(
      "p",
      { className: "vs" },
      winner ? "beat " : `${a.name} vs ${b.name} · `,
      winner ? el("b", { textContent: loser.name }) : null,
      ` in ${minutes(last.duration)}`,
      ...stats,
      " · today ",
      el("b", { textContent: tally(last.today) }),
      " · all time ",
      el("b", { textContent: tally(last.all_time) }),
    ),
  );
}

let bracketKey;

function renderStrip(status) {
  const t = status.table;
  const { elapsed, ...game } = t.game || {};
  const key = JSON.stringify([started, status.remote_url, t.state, t.version, t.game_over, game, t.last && t.last.id]);
  if (key !== stripKey) {
    stripKey = key;
    let content;
    if (t.state === "setup") content = setupStrip(t);
    else if (t.state === "playing") content = playingStrip(t);
    else if (t.game_over && t.last) content = overStrip(t);
    else content = freeStrip(t, status);
    strip.replaceChildren(content);
  }
  const nextBracketKey = JSON.stringify([t.tournament, game.id]);
  if (nextBracketKey !== bracketKey) {
    bracketKey = nextBracketKey;
    const bracket = $("#tournament");
    bracket.hidden = !t.tournament;
    if (t.tournament) drawBracket(bracket, t.tournament, t.players, t.game?.id);
  }
  const clock = strip.querySelector('[data-clock="game"]');
  if (clock && t.game) clock.textContent = minutes(t.game.elapsed);
}

// --- Sounds and animations for what changed since the last status (effects.js), on the strip just drawn.

function showEffects(events, status) {
  const shown = events.filter((e) => e.type !== "replay" || shotReplay(status)); // not in fixed delay or live
  if (status.table.sound) {
    Effects.preload(status.sounds);
    Effects.play(shown, status.sounds);
  }
  const boxes = strip.querySelectorAll(".game > .player"); // in the order of the game's players
  for (const e of shown) {
    const box = boxes[e.side];
    switch (e.type) {
      case "replay": Effects.restart(panels.main, "fade"); break;
      case "pot": Effects.dropBall(box, e.colour); break;
      case "foul": Effects.restart(box, "foul"); break;
      case "score": Effects.countUp(box && box.querySelector(".score"), e.from, e.to); break;
      case "turn": Effects.restart(box, "turn-in"); break;
      case "win": Effects.restart(strip.querySelector(".over .who"), "win"); break;
      default: break;
    }
  }
}

// --- Replay bar: how far the replay is, moved smoothly between status updates.

let bar = null; // { position, duration, at } of the replay shown, or null
let drawing = false; // whether the drawing loop runs

function showProgress(replay) {
  progress.hidden = replay === null;
  bar = replay && { position: replay.position, duration: replay.duration, at: performance.now() };
  if (bar && !drawing) {
    drawing = true;
    requestAnimationFrame(drawProgress);
  }
}

function drawProgress() {
  if (!bar) {
    drawing = false;
    return;
  }
  const position = Math.min(bar.duration, bar.position + (performance.now() - bar.at) / 1000);
  progress.querySelector(".fill").style.width = `${(100 * position) / bar.duration}%`;
  progress.querySelector(".time").textContent = `1×   ${position.toFixed(1)} / ${bar.duration.toFixed(1)} s`;
  requestAnimationFrame(drawProgress);
}

// Whether the last poll got no answer. The first status after that is not compared with the one before the
// gap, or everything that happened meanwhile (a pot and the win, say) would play at once.
let offline = false;

function goOffline() {
  offline = true;
  $("#offline").hidden = false;
  for (const panel of Object.values(panels)) setStream(panel.querySelector(":scope > img"), null);
  showProgress(null);
}

async function poll() {
  try {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) throw new Error(`status ${response.status}`);
    const status = await response.json();
    if (started !== null && status.started !== started) {
      location.reload(); // the server restarted, maybe with new code: start clean
      return;
    }
    started = status.started;
    const before = offline ? null : last;
    offline = false;
    last = status;
    $("#offline").hidden = true;
    render(status);
    showEffects(Effects.changes(before, status), status);
  } catch {
    goOffline();
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

// Replay last shot and Skip go to the server, so every screen follows.
async function shotCommand(action) {
  try {
    const response = await fetch(`/api/shots/${action}`, { method: "POST" });
    if (!response.ok) throw new Error();
    if (action === "replay") {
      const result = await response.json();
      note(result.replaying ? "" : "No shot footage available yet.");
    }
  } catch {
    note("The replay command failed. Try again.");
  }
}

const savedDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });
const savedPlayer = $("#saved-player");
const savedVideo = savedPlayer.querySelector("video");
const replaySpeed = savedPlayer.querySelector(".replay-speed");
const speedButtons = replaySpeed.querySelectorAll("button[data-speed]");
const playerStatus = savedPlayer.querySelector("[role=status]");
const replayCodec = 'video/mp4; codecs="avc1.42C02A"';
let replayRequest;
let replayVideoUrl;

function clearSavedVideo() {
  replayRequest?.abort();
  savedVideo.pause();
  savedVideo.removeAttribute("src");
  savedVideo.load();
  savedVideo.hidden = true;
  replaySpeed.hidden = true;
  if (replayVideoUrl) URL.revokeObjectURL(replayVideoUrl);
  replayVideoUrl = undefined;
}

savedPlayer.addEventListener("close", () => {
  if (!savedPlayer.open) clearSavedVideo();
});

savedVideo.addEventListener("error", () => {
  if (!savedPlayer.open) return;
  replayRequest?.abort();
  playerStatus.textContent = "Could not play this replay. Try again.";
});

savedVideo.addEventListener("loadeddata", () => {
  if (!savedPlayer.open) return;
  savedVideo.hidden = false;
  replaySpeed.hidden = false;
  playerStatus.textContent = "";
});

for (const button of speedButtons) {
  button.addEventListener("click", () => {
    savedVideo.playbackRate = Number(button.dataset.speed);
  });
}

savedVideo.addEventListener("ratechange", () => {
  for (const button of speedButtons) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.speed) === savedVideo.playbackRate));
  }
});

function showSavedVideo(source) {
  replayVideoUrl = URL.createObjectURL(source);
  savedVideo.src = replayVideoUrl;
}

function waitForMedia(target, event, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    function finish(callback, value) {
      listeners.abort();
      callback(value);
    }
    target.addEventListener(event, () => finish(resolve), options);
    target.addEventListener("error", () => finish(reject, new Error("Could not buffer replay")), options);
    signal.addEventListener("abort", () => finish(reject, signal.reason), options);
  });
}

async function playReplayStream(body, duration, signal) {
  const media = new MediaSource();
  const opened = waitForMedia(media, "sourceopen", signal);
  showSavedVideo(media);
  await opened;
  const buffer = media.addSourceBuffer(replayCodec);
  media.duration = duration;
  const reader = body.getReader();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (signal.aborted) return;
      if (done) break;
      buffer.appendBuffer(value);
      await waitForMedia(buffer, "updateend", signal);
    }
    media.endOfStream();
  } finally {
    reader.releaseLock();
  }
}

async function watchSavedReplay({ id, duration }) {
  clearSavedVideo();
  const request = new AbortController();
  replayRequest = request;
  savedPlayer.querySelector("h2").textContent = `Saved replay #${id}`;
  playerStatus.textContent = "Preparing video…";
  savedPlayer.showModal();
  const streaming = typeof MediaSource !== "undefined" && MediaSource.isTypeSupported(replayCodec);
  try {
    const format = streaming ? "playback" : "export";
    const result = await fetch(`/api/shots/saved/${id}/${format}`, { signal: request.signal });
    if (request.signal.aborted) return;
    if (result.status === 404) {
      playerStatus.textContent = "That replay is no longer available.";
      return;
    }
    if (!result.ok) throw new Error();
    if (streaming) {
      await playReplayStream(result.body, duration, request.signal);
    } else {
      const video = await result.blob();
      if (request.signal.aborted) return;
      showSavedVideo(video);
    }
  } catch {
    if (!request.signal.aborted) {
      request.abort();
      playerStatus.textContent = "Could not play this replay. Try again.";
    }
  }
}

async function downloadReplay(result, filename) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await result.blob());
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

const savedList = savedDialog.querySelector("ul");
const exportSelected = savedDialog.querySelector(".export-selected");
let exportingSelection = false;
let savedListRequest = 0;

function selectedReplayIds() {
  return Array.from(savedList.querySelectorAll("input:checked"), (input) => Number(input.value));
}

function updateSelectedExport() {
  const count = selectedReplayIds().length;
  exportSelected.disabled = exportingSelection || count < 2;
  exportSelected.textContent = exportingSelection ? "Exporting…" : `Export selected (${count})`;
}

savedList.addEventListener("change", updateSelectedExport);
exportSelected.addEventListener("click", async () => {
  const ids = selectedReplayIds();
  if (exportingSelection || ids.length < 2) return;
  const message = savedDialog.querySelector("[role=status]");
  exportingSelection = true;
  updateSelectedExport();
  message.textContent = `Preparing ${ids.length} shots as one MP4…`;
  try {
    const result = await fetch("/api/shots/saved/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ids),
    });
    if (result.status === 404) {
      const { detail } = await result.json();
      message.textContent = detail;
      return;
    }
    if (!result.ok) throw new Error();
    await downloadReplay(result, "game-replays.mp4");
    message.textContent = "";
  } catch {
    message.textContent = "Could not export the selected replays. Try again.";
  } finally {
    exportingSelection = false;
    updateSelectedExport();
  }
});

async function openSavedReplays() {
  const request = ++savedListRequest;
  const message = savedDialog.querySelector("[role=status]");
  savedList.replaceChildren();
  updateSelectedExport();
  message.textContent = "Loading saved replays…";
  savedDialog.showModal();
  try {
    const response = await fetch("/api/shots/saved", { cache: "no-store" });
    if (!response.ok) throw new Error();
    const replays = await response.json();
    if (request !== savedListRequest || !savedDialog.open) return;
    message.textContent = replays.length ? "" : "No saved replays yet.";
    for (const replay of replays) {
      const item = document.createElement("li");
      const selection = document.createElement("label");
      selection.className = "select-replay";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = String(replay.id);
      checkbox.setAttribute("aria-label", `Select replay #${replay.id}`);
      selection.append(checkbox);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "watch-replay";
      let label = "";
      if (replay.is_break) {
        button.className += " break-replay";
        label = " · Break";
      } else if (replay.is_last_shot) {
        button.className += " last-shot-replay";
        label = " · Last shot";
      }
      const date = savedDate.format(replay.recorded_at * 1000);
      button.textContent = `#${replay.id}${label} · ${date} · ${replay.duration.toFixed(1)} s`;
      button.setAttribute("aria-haspopup", "dialog");
      button.addEventListener("click", () => watchSavedReplay(replay));
      const download = document.createElement("button");
      download.type = "button";
      download.textContent = "Export MP4";
      download.setAttribute("aria-label", `Export replay #${replay.id} as MP4`);
      download.addEventListener("click", async () => {
        download.disabled = true;
        download.textContent = "Exporting…";
        message.textContent = "";
        try {
          const result = await fetch(`/api/shots/saved/${replay.id}/export`);
          if (result.status === 404) {
            item.remove();
            updateSelectedExport();
            message.textContent = "That replay is no longer available.";
            return;
          }
          if (!result.ok) throw new Error();
          await downloadReplay(result, `shot-${replay.id}.mp4`);
        } catch {
          message.textContent = "Could not export this replay. Try again.";
        } finally {
          download.disabled = false;
          download.textContent = "Export MP4";
        }
      });
      item.append(selection, button, download);
      savedList.append(item);
    }
  } catch {
    if (request === savedListRequest && savedDialog.open) {
      message.textContent = "Could not load saved replays.";
    }
  }
}

// --- Controls: a bar that always shows above the pictures. The mouse pointer shows when someone moves the
// mouse and hides again by itself. Kiosk mode has no title bar, so Minimise and Close ask the app to do it
// (see window.py).

const POINTER_HIDE_MS = 4000;
const controls = $("#controls");
let hideTimer = null;

// One place for what the buttons and the keys do. False for an action that isn't about the picture.
function setMode(action) {
  switch (action) {
    case "shots":
    case "delay":
    case "live":
      mode.view = action;
      break;
    case "virtual":
      mode.view = action;
      layoutLoop();
      break;
    case "inset": mode.inset = !mode.inset; break;
    case "replay-shot":
      mode.view = "shots";
      shotCommand("replay");
      break;
    case "saved-replays":
      if (!savedDialog.open) openSavedReplays();
      return true;
    case "skip":
      shotCommand("skip");
      return true;
    default: return false;
  }
  if (last) render(last);
  updateControls();
  return true;
}

function updateControls() {
  const pressed = {
    shots: mode.view === "shots",
    delay: mode.view === "delay",
    live: mode.view === "live",
    virtual: mode.view === "virtual",
    inset: mode.view === "delay" && mode.inset,
  };
  for (const [action, on] of Object.entries(pressed)) {
    controls.querySelector(`[data-action="${action}"]`).setAttribute("aria-pressed", String(on));
  }
  controls.querySelector('[data-action="inset"]').disabled = mode.view !== "delay";
  controls.querySelector('[data-action="skip"]').disabled = !(last && shotReplay(last));
  controls.querySelector(".window-buttons").hidden = last !== null && !last.window_controls;
}

function note(text) {
  controls.querySelector(".note").textContent = text;
}

// Someone is using the mouse or keyboard: show the pointer until they stop for a few seconds.
function showPointer() {
  document.body.classList.add("pointer");
  clearTimeout(hideTimer);
  hideTimer = setTimeout(hidePointer, POINTER_HIDE_MS);
}

function hidePointer() {
  clearTimeout(hideTimer);
  if (controls.matches(":hover")) {
    hideTimer = setTimeout(hidePointer, POINTER_HIDE_MS); // still pointing at a button
    return;
  }
  document.body.classList.remove("pointer");
  note("");
}

async function windowAction(action) {
  note("");
  try {
    const response = await fetch(`/api/window/${action}`, {
      method: "POST",
      headers: { "X-Screen-Control": "1" },
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `status ${response.status}`);
    }
    hidePointer();
  } catch (error) {
    note(`Could not ${action} (${error.message}). Alt+F4 closes the screen.`);
    showPointer();
  }
}

controls.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const action = button.dataset.action;
  if (!setMode(action)) windowAction(action);
  showPointer();
});

document.addEventListener("mousemove", (event) => {
  // The browser sends a move without movement when the page (re)loads under a resting mouse: not a person.
  if (event.movementX || event.movementY) showPointer();
});
document.addEventListener("pointerdown", showPointer);

const KEYS = { a: "shots", d: "delay", l: "live", v: "virtual", i: "inset", r: "replay-shot", " ": "skip" };

document.addEventListener("keydown", (event) => {
  if (savedDialog.open || $("#game-recordings")?.open || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key === " " && event.target instanceof HTMLButtonElement) return;
  const key = event.key.toLowerCase();
  if (key in KEYS) {
    if (key === " ") event.preventDefault();
    setMode(KEYS[key]);
    return;
  }
  switch (key) {
    case "f":
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen();
      break;
    default: break;
  }
});

updateControls();
poll();
