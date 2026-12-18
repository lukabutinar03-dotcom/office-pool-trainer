// Phone remote: shows only the buttons for what the table screen is doing now, and sends taps to the server.
//
// The server holds the state (games.py). This page waits on /api/table?after=<version>&settings=<count>,
// which answers as soon as anything changes, and redraws from it. Every tap is a command with its own id, sent
// again unchanged if the network drops it, so a retry never counts twice. Commands that act on what this phone
// shows carry the version it was drawn from; if someone else changed things in between, the server says
// "conflict", and the page redraws so the player can look again (decision record 0002, point 4).
//
// A phone that sleeps or changes network can leave a request on a connection that is gone, and the browser
// may never say so (#47). So every request has a time limit, and the page stops waiting while it is in the
// background and asks again the moment it is back in front: a remote opened again mid-game shows the game as
// it is now. Remotes left in background tabs hold no connection, so they never use up the few a phone's
// browser allows to the table PC.
"use strict";

const RETRIES = [500, 1000, 2000, 4000]; // ms to wait before each retry of a command that got no answer
const SEND_TIMEOUT = 5000; // ms a command may take before it is sent again
const WAIT_TIMEOUT = 30000; // ms for a wait for a change: the server answers within 20 s (WAIT_LONGEST)
const $ = (sel) => document.querySelector(sel);

let view = null; // the last state from the server
let started = null; // server run id: a change means a restart (a deploy), so reload for new page code
let busy = false; // a command is on its way
let local = null; // the current prompt or setup screen on this phone

// --- talking to the server

function newId() {
  // crypto.randomUUID needs https; getRandomValues works on the plain http of the office network.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// `fetch` with a time limit for the whole answer, body included. Rejects when the limit passes or `controller`
// is aborted. The body of a refusal (not ok) is `{}` when it isn't JSON.
async function request(url, options, ms, controller = new AbortController()) {
  const timer = setTimeout(() => controller.abort(), ms);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    const data = response.ok ? await response.json() : await response.json().catch(() => ({}));
    return { ok: response.ok, status: response.status, data };
  } finally {
    clearTimeout(timer);
  }
}

// `keep` leaves a question this phone has open (such as "End game, who won?"): for the sound switch.
async function send(action, args = {}, keep = false) {
  if (busy || !view) return;
  busy = true;
  note("Sending…");
  render();
  const body = JSON.stringify({ id: newId(), action, version: view.version, game: view.game?.id, ...args });
  try {
    for (let attempt = 0; ; attempt++) {
      try {
        const options = { method: "POST", headers: { "Content-Type": "application/json" }, body };
        const response = await request("/api/command", options, SEND_TIMEOUT);
        if (!response.ok) {
          note(response.data.detail || `The table PC said no (${response.status}).`);
          return;
        }
        const answer = response.data;
        if (answer.conflict) note("Someone else changed it just now. Here's how it looks.");
        else if (answer.error) note(answer.error);
        else if (answer.ok) note(CONFIRMATIONS[action] || "", "success");
        if ((answer.ok || answer.conflict) && !keep) {
          local = action === "add_tournament_player" && local === "tournament-add" ? "tournament" : null;
        }
        show(answer.view);
        return answer;
      } catch {
        if (attempt >= RETRIES.length) {
          note("No answer from the table PC. Tap again.");
          return;
        }
        await sleep(RETRIES[attempt]); // same id: if the first try got through, the server ignores this one
      }
    }
  } finally {
    busy = false;
    render();
  }
}

let wait = null; // the wait for a change on its way: { controller, dropped }

// Resolves once the page is in front (at once if it is).
function inFront() {
  if (document.visibilityState !== "hidden") return Promise.resolve();
  return new Promise((resolve) => {
    const seen = () => {
      if (document.visibilityState === "hidden") return;
      document.removeEventListener("visibilitychange", seen);
      resolve();
    };
    document.addEventListener("visibilitychange", seen);
  });
}

async function follow() {
  for (;;) {
    await inFront();
    const current = { controller: new AbortController(), dropped: false };
    wait = current;
    try {
      const after = view ? `?after=${view.version}&settings=${view.settings}` : "";
      const response = await request(`/api/table${after}`, { cache: "no-store" }, WAIT_TIMEOUT, current.controller);
      if (!response.ok) throw new Error(`status ${response.status}`);
      const next = response.data;
      if (started !== null && next.started !== started) {
        location.reload();
        return;
      }
      started = next.started;
      $("#offline").hidden = true;
      show(next);
    } catch {
      if (current.dropped) continue; // dropped on purpose (see `again`): not a lost connection
      $("#offline").hidden = false;
      await sleep(1500);
    } finally {
      if (wait === current) wait = null;
    }
  }
}

// Drops the wait for a change, so `follow` asks again: at once when the page is in front (the connection the
// old wait used may be gone after the phone slept), or once it is back in front when it went to the background.
function again() {
  if (wait === null) return;
  wait.dropped = true;
  wait.controller.abort();
}

document.addEventListener("visibilitychange", again);
window.addEventListener("pageshow", (event) => event.persisted && again()); // back from the back-forward cache
window.addEventListener("online", again);

let waiting = false; // a redraw is waiting until the name field is left

function addingPlayer() {
  return local === "add" || local === "tournament-add";
}

function settingUpTournament() {
  return local === "tournament" || local === "tournament-add";
}

function typingName() {
  const focused = document.activeElement;
  return focused !== null && focused.matches("form.name input");
}

function show(next) {
  if (started !== null && next.started !== started) {
    location.reload();
    return;
  }
  // A long poll can deliver an older snapshot after a command's response.
  if (view && (next.version < view.version || next.settings < view.settings)) return;
  if (view && next.version === view.version && !view.game_over && next.game_over) return;
  const changed = !view || next.version !== view.version || next.settings !== view.settings
    || next.game_over !== view.game_over;
  if (view && (next.state !== view.state || next.game?.id !== view.game?.id)) local = null;
  if (view?.game?.score?.rack?.revision !== next.game?.score?.rack?.revision) local = null;
  if (settingUpTournament() && next.tournament?.winner === null) local = null;
  if (local === "cancel-tournament" && next.version !== view.version) local = null;
  view = next;
  if (!changed && !waiting) return; // the wait for a change timed out: nothing to redraw
  if (typingName() && addingPlayer()) {
    // Redrawing would replace the field and close the phone's keyboard mid-name: wait until it's left.
    waiting = true;
    return;
  }
  waiting = false;
  render();
}

document.addEventListener("focusout", () => {
  setTimeout(() => {
    if (waiting && !typingName()) show(view);
  }, 0);
});

const CONFIRMATIONS = {
  start: "Game started.",
  start_tournament: "Tournament started.",
  rematch: "Rematch started.",
  end: "Game ended.",
  pot: "Score recorded.",
  foul: "Foul recorded.",
  foul_detail: "Foul updated.",
  swap: "Turn changed.",
  rack_shot: "Shot confirmed.",
  rack_choice: "Break decision saved.",
  rack_undo: "Rack action undone.",
  undo: "Last action undone.",
  add_player: "Player added.",
  add_tournament_player: "Player added.",
};

function note(text, tone = "pending") {
  const status = $("#note");
  status.textContent = text;
  status.dataset.tone = tone;
}

// --- drawing

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null) continue;
    if (key === "on") node.addEventListener("click", value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child !== null && child !== undefined) node.append(child);
  return node;
}

function button(label, action, { cls = "", hint = null, disabled = false, key = label } = {}) {
  const b = el("button", {
    type: "button",
    className: cls,
    disabled,
    "aria-disabled": busy ? "true" : null,
    "data-focus-key": key,
    on: () => { if (!busy) action(); },
  });
  b.append(el("span", { textContent: label }));
  if (hint) b.append(el("em", { textContent: hint }));
  return b;
}

const nameOf = (id) => (view.players.find((p) => p.id === id) || { name: "?" }).name;

function header(over, title) {
  $("header .over").textContent = over;
  $("h1").textContent = title;
  document.title = `${title} · Pool trainer`;
}

function shotButtons() {
  return el(
    "div",
    { className: "row" },
    button("Replay last shot", () => send("replay")),
    button("Skip replay", () => send("skip")),
  );
}

function renderIdle(box, actions) {
  const last = view.last;
  const canRematch = last && !last.tournament_match;
  if (view.game_over && last) {
    const winner = last.players.find((p) => p.id === last.winner);
    header(`${gameLabel(last)} · game over`, winner ? `${winner.name} won` : "No result");
  } else {
    header("Table's free", "Play a game");
  }

  if (settingUpTournament()) {
    renderTournamentSetup(box, actions);
    return;
  }
  if (view.tournament) renderTournament(box);

  if (local === "rematch" && canRematch) {
    // 0003 point 5: same players, same game; the loser of the last game breaks unless they choose otherwise.
    const loser = last.players.find((p) => p.id !== last.winner && last.winner !== null);
    box.append(el("h2", { textContent: `Rematch · ${gameLabel(last)} · who breaks?` }));
    for (const p of last.players) {
      box.append(
        button(p.name, () => send("rematch", { breaker: p.id }), {
          cls: loser && p.id === loser.id ? "picked" : "",
          hint: loser && p.id === loser.id ? "lost last game" : null,
        }),
      );
    }
    box.append(button("Back", () => ((local = null), render()), { cls: "quiet" }));
    return;
  }

  actions.append(button("Start game", () => send("new_game", { result_only: true }), { cls: "go" }));
  if (!view.tournament || view.tournament.winner !== null) {
    actions.append(button("New tournament", () => {
      tournamentPicks.clear();
      tournamentKind = resultOptions()[0].value;
      local = "tournament";
      render();
    }));
  }
  if (canRematch) {
    box.append(
      button(`Rematch · ${last.players[0].name} vs ${last.players[1].name}`, () => ((local = "rematch"), render()), {
        hint: gameLabel(last),
      }),
    );
  }
  box.append(shotButtons());
}

const tournamentPicks = new Set();
let tournamentKind;

function gameLabel(game) {
  return game.rulebook ? `WPA ${game.kind}` : game.kind;
}

function gameOptions() {
  return view.kinds.flatMap((kind) => view.rulebooks?.[kind]
    ? [
      { kind, label: `WPA ${kind}`, rulebook: view.rulebooks[kind], value: `wpa-${kind}` },
      { kind, label: `Casual ${kind}`, value: kind },
    ]
    : [{ kind, label: kind, value: kind }]);
}

function resultOptions() {
  return view.kinds.map((kind) => ({ kind, label: kind, result_only: true, value: `result-${kind}` }));
}

function gamePicker(value, change) {
  const select = el("select", { "aria-label": "Game type", className: "game-picker", "data-focus-key": "game-type" });
  const groups = [["Winner only", resultOptions()], ["Manual scoring", gameOptions()]];
  for (const [label, options] of groups) {
    const group = el("optgroup", { label });
    for (const option of options) {
      group.append(el("option", { value: option.value, textContent: `${option.label} · ${label.toLowerCase()}` }));
    }
    select.append(group);
  }
  select.value = value;
  select.addEventListener("change", () => change(select.value));
  return select;
}

function gameChoice(value) {
  const { kind, rulebook, result_only } = [...resultOptions(), ...gameOptions()].find((option) => option.value === value);
  return { kind, rulebook, result_only };
}

function renderTournamentSetup(box, actions) {
  header("", "Set up a tournament");
  const kind = gamePicker(tournamentKind, (value) => { tournamentKind = value; });
  const count = el("h2", { textContent: `Players · ${tournamentPicks.size} selected` });
  const submit = button("Start tournament", () => {
    send("start_tournament", { ...gameChoice(tournamentKind), players: [...tournamentPicks] }, true);
  }, { cls: "go", disabled: tournamentPicks.size < 2 });
  box.append(
    el("label", { className: "rack-field" }, "Game type", kind),
    count,
    el("p", {
      className: "tournament-help",
      textContent: "Pick 2 to 16 players. Starting draws the bracket and opens the first match.",
    }),
    addPlayerControl("tournament-add", "tournament"),
  );
  const players = el("div", { className: "tournament-picks" });
  for (const player of view.players) {
    const pick = el("input", {
      type: "checkbox",
      checked: tournamentPicks.has(player.id),
      "data-focus-key": `tournament-player-${player.id}`,
    });
    pick.addEventListener("change", () => {
      if (pick.checked && tournamentPicks.size === 16) pick.checked = false;
      if (pick.checked) tournamentPicks.add(player.id);
      else tournamentPicks.delete(player.id);
      count.textContent = `Players · ${tournamentPicks.size} selected`;
      submit.disabled = tournamentPicks.size < 2;
    });
    players.append(el("label", {}, pick, player.name));
  }
  box.append(players);
  actions.append(el("div", { className: "setup-actions" },
    button("Back", () => { local = null; render(); }, { cls: "quiet" }), submit,
  ));
}

function renderTournament(box) {
  const tournament = view.tournament;
  const section = el("section", { className: "tournament" });
  drawBracket(section, tournament, view.players, view.game?.id);
  if (tournament.winner !== null) {
    section.append(button("Dismiss bracket", () => send("clear_tournament")));
  } else {
    const matches = tournament.rounds.at(-1);
    for (const [index, match] of matches.entries()) {
      if (match.winner !== null || match.game !== null) continue;
      const [first, second] = match.players;
      section.append(button(`Start ${nameOf(first)} vs ${nameOf(second)}`, () => {
        send("start_match", { match: index, breaker: first });
      }, { hint: `${nameOf(first)} breaks`, key: `tournament-match-${index}` }));
    }
    if (local === "cancel-tournament") {
      section.append(
        el("p", { textContent: "Clear this tournament bracket? Played games stay in the results." }),
        button("Keep tournament", () => { local = null; render(); }),
        button("Clear bracket", () => send("clear_tournament")),
      );
    } else {
      section.append(button("Cancel tournament", () => { local = "cancel-tournament"; render(); }));
    }
  }
  box.append(section);
}

function addPlayerControl(prompt, returnTo) {
  if (local !== prompt) {
    return button("Add player", () => {
      local = prompt;
      render();
      $("form.name input").focus();
    }, { cls: "add" });
  }
  const input = el("input", {
    type: "text",
    name: "name",
    maxLength: 30,
    autocomplete: "off",
    autocapitalize: "words",
    enterKeyHint: "done",
    placeholder: "Name",
    ariaLabel: "New player's name",
  });
  const form = el(
    "form",
    { className: "name" },
    input,
    el("button", { type: "submit", textContent: "Add", "data-focus-key": "submit-player" }),
    button("Cancel", () => { local = returnTo; render(); }, { cls: "quiet", key: "cancel-player" }),
  );
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!busy && input.value.trim()) {
      waiting = false;
      const action = prompt === "tournament-add" ? "add_tournament_player" : "add_player";
      send(action, { name: input.value });
    }
  });
  return form;
}

function renderSetup(box, actions) {
  const setup = view.setup;
  header("New game", "Set up a game");
  box.append(el("h2", { textContent: "Game type" }));

  const prefix = setup.result_only ? "result-" : setup.rulebook ? "wpa-" : "";
  box.append(gamePicker(prefix + setup.kind, (value) => send("kind", gameChoice(value))));

  box.append(el("h2", { textContent: `Players · ${setup.picked.length} of 2 selected` }));
  const list = el("div", { className: "players" });
  for (const p of view.players) {
    const at = setup.picked.indexOf(p.id);
    const choice = button(p.name, () => send("pick", { player: p.id }), {
      cls: at >= 0 ? "picked" : "",
      hint: at >= 0 ? `Player ${at + 1}` : null,
      key: `player-${p.id}`,
    });
    choice.setAttribute("aria-pressed", String(at >= 0));
    list.append(choice);
  }
  list.append(addPlayerControl("add", null));
  box.append(list);

  if (setup.picked.length === 2) {
    box.append(el("h2", { textContent: "Who breaks?" }));
    const breaks = el("div", { className: "chips" });
    for (const id of setup.picked) {
      const b = button(nameOf(id), () => send("breaker", { player: id }), { key: `breaker-${id}` });
      b.setAttribute("aria-pressed", String(id === setup.breaker));
      breaks.append(b);
    }
    box.append(breaks);
  }

  const ready = setup.picked.length === 2 && setup.breaker !== null;
  actions.append(el(
    "div",
    { className: "setup-actions" },
    button("Cancel setup", () => send("cancel"), { cls: "quiet" }),
    button("Start game", () => send("start"), { cls: "go", disabled: !ready }),
  ));
}

// --- the score (decision record 0002 point 5, turns 0003 point 6)

const FOUL_KINDS = [
  ["cue_ball", "Cue ball in"],
  ["no_rail", "No rail"],
  ["wrong_ball", "Wrong ball first"],
  ["double_hit", "Double hit"],
  ["off_table", "Object ball driven off the table"],
  ["other", "Other"],
];

// What differs between kinds of game (game_kinds.py): whether a pot names its ball, the foul penalties and
// what a run is called.
function rules(game) {
  return view.rules?.[game.kind] || { points: false, penalties: [], run: "run", balls: [] };
}

function tapText(tap, game) {
  if (tap.action === "swap") return `Table handed to ${tap.name}`;
  if (tap.action === "pot") return tap.ball ? `${tap.name} potted the ${tap.ball}` : `${tap.name} potted`;
  const kind = FOUL_KINDS.find(([k]) => k === tap.kind);
  const other = game.players.find((p) => p.id !== tap.player);
  const penalty = tap.penalty ? ` · ${tap.penalty} to ${other.name}` : "";
  return `Foul by ${tap.name}${kind ? ` · ${kind[1].toLowerCase()}` : ""}${penalty}`;
}

function scoreBoard(game) {
  const score = game.score;
  const side = (p, i) => {
    const s = score.players[i];
    const atTable = score.turn === p.id;
    const run = `${rules(game).run} ${score.run}`;
    const meta = [atTable && score.run ? run : null];
    if (s.fouls) meta.push(`${s.fouls} foul${s.fouls === 1 ? "" : "s"}`);
    if (s.consecutive) meta.push(`${s.consecutive} consecutive`);
    return el(
      "div",
      { className: `side${atTable ? " turn" : ""}` },
      el("span", { className: "who", textContent: p.name }),
      el("b", { textContent: String(s.score) }),
      atTable ? el("span", { className: "turn-label", textContent: "At the table" }) : null,
      meta.some(Boolean) ? el("small", { textContent: meta.filter(Boolean).join(" · ") }) : null,
    );
  };
  return el("div", { className: "board" }, ...game.players.map(side));
}

function scoreButtons(game) {
  const balls = rules(game).balls;
  const columns = el("div", { className: "columns" });
  for (const p of game.players) {
    const column = el("div", { className: `column${game.score.turn === p.id ? " turn" : ""}` });
    column.append(el("h2", { textContent: p.name }));
    if (balls.length) {
      const row = el("div", { className: "balls" });
      for (const { ball, points, colour, text, wide, outline } of balls) {
        const cls = `ball${wide ? " wide" : ""}${outline ? " outline" : ""}`;
        const b = button(String(points), () => send("pot", { player: p.id, ball }), { cls, key: `pot-${p.id}-${ball}` });
        b.style.setProperty("--ball", colour);
        b.style.setProperty("--ball-text", text);
        b.setAttribute("aria-label", `${p.name} potted the ${ball}`);
        row.append(b);
      }
      column.append(row);
    } else {
      const pot = button("Potted", () => send("pot", { player: p.id }), { cls: "pot", key: `pot-${p.id}` });
      pot.setAttribute("aria-label", `Potted for ${p.name}`);
      column.append(pot);
    }
    const foul = button("Foul", () => send("foul", { player: p.id }), { cls: "foul", key: `foul-${p.id}` });
    foul.setAttribute("aria-label", `Foul by ${p.name}`);
    column.append(foul);
    columns.append(column);
  }
  return columns;
}

// The second tap on a foul: its kind, and its penalty in a kind with penalties (snooker). Shown while the foul is the last tap.
function foulDetail(game, tap) {
  const box = el("div", { className: "detail" });
  box.append(el("h2", { textContent: `Foul by ${tap.name} · what kind?` }));
  const kinds = el("div", { className: "chips" });
  for (const [kind, label] of FOUL_KINDS) {
    const b = button(label, () => send("foul_detail", { tap: tap.id, kind: tap.kind === kind ? null : kind }));
    b.setAttribute("aria-pressed", String(tap.kind === kind));
    kinds.append(b);
  }
  box.append(kinds);
  if (rules(game).penalties.length) {
    const penalties = el("div", { className: "chips" });
    for (const penalty of rules(game).penalties) {
      const b = button(`${penalty} points`, () => send("foul_detail", { tap: tap.id, penalty }));
      b.setAttribute("aria-pressed", String(tap.penalty === penalty));
      penalties.append(b);
    }
    box.append(penalties);
  }
  return box;
}

function renderPlaying(box, actions) {
  const game = view.game;
  const score = game.score;
  if (score?.rack) {
    if (game.kind === "9-ball") {
      header(`Today ${game.today[0]}–${game.today[1]}`, local === "end" ? "End rack" : gameLabel(game));
      NineBallRemote.render(box, actions, game);
    } else {
      EightBallRemote.render(box, actions, game);
    }
    return;
  }
  header(`Today ${game.today[0]}–${game.today[1]}`, local === "end" ? "End game" : game.kind);

  if (local === "end") {
    // The player ahead is already selected (0002 point 5).
    box.append(el("h2", { textContent: "Who won?" }));
    for (const [i, p] of game.players.entries()) {
      const leads = score?.leader === p.id;
      box.append(
        button(`${p.name} won`, () => send("end", { winner: p.id }), {
          cls: leads ? "picked" : "",
          hint: leads ? `leads ${score.players[i].score}–${score.players[1 - i].score}` : null,
        }),
      );
    }
    box.append(
      button("No result", () => send("end", { winner: null }), { cls: "quiet", hint: "doesn't count" }),
      button("Back to the game", () => ((local = null), render()), { cls: "quiet" }),
    );
    return;
  }
  if (game.result_only) {
    box.append(
      el("h2", { textContent: game.players.map((p) => p.name).join(" vs ") }),
      el("p", { textContent: "Play the game, then record who won." }),
      shotButtons(),
    );
    actions.append(button("Record result", () => { local = "end"; render(); }, { cls: "go" }));
    return;
  }
  box.append(scoreBoard(game));
  box.append(scoreButtons(game));

  const tap = score.last_tap;
  if (tap && tap.action === "foul") box.append(foulDetail(game, tap));
  actions.append(
    el(
      "div",
      { className: "last" },
      el("div", {},
        el("p", { className: "last-label", textContent: "Last action" }),
        el("p", { className: "last-value", textContent: tap ? tapText(tap, game) : "No actions yet" }),
      ),
      button("Undo", () => send("undo", { tap: tap.id }), { disabled: !tap }),
    ),
  );
  const other = game.players.find((p) => p.id !== score.turn);
  box.append(button(`Swap turn · ${other.name}`, () => send("swap"), { cls: "quiet", key: "swap" }));
  box.append(shotButtons());
  box.append(button("End game", () => ((local = "end"), render()), { cls: "end" }));
}

// Sound effects on the table screen: off unless someone turns them on, since it is an open-plan office.
function renderSound() {
  const sound = $("#sound");
  sound.hidden = false;
  sound.setAttribute("aria-disabled", String(busy));
  sound.textContent = view.sound ? "🔊 Sound on" : "🔇 Sound off";
  sound.setAttribute("aria-pressed", String(view.sound));
  sound.title = "Sound effects on the table screen";
}

$("#sound").addEventListener("click", () => send("sound", { on: !view.sound }, true));

function render() {
  if (!view) return;
  renderSound();
  const box = $("#buttons");
  const actions = $("#actions");
  const focused = document.activeElement;
  const editing = focused instanceof HTMLInputElement;
  const key = focused?.matches(":focus-visible") ? focused.dataset.focusKey : null;
  // Keep the add-player form intact during unrelated redraws, including its draft and selection.
  const form = addingPlayer() ? box.querySelector("form.name") : null;
  box.replaceChildren();
  actions.replaceChildren();
  if (view.state === "setup") renderSetup(box, actions);
  else if (view.state === "playing") renderPlaying(box, actions);
  else renderIdle(box, actions);
  if (form && box.querySelector("form.name")) {
    box.querySelector("form.name").replaceWith(form);
    if (editing) focused.focus({ preventScroll: true });
  }
  if (key) {
    const next = $(`[data-focus-key="${CSS.escape(key)}"]:not(:disabled)`);
    (next || $("h1")).focus({ preventScroll: true });
  }
}

// Leave room for the sticky footer when the browser scrolls a focused control into view.
const actionBar = $("#action-bar");
new ResizeObserver(() => {
  document.documentElement.style.setProperty("--action-bar-height", `${actionBar.offsetHeight}px`);
}).observe(actionBar, { box: "border-box" });

follow();
