'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function load(file, document, globals = {}) {
  const source = fs.readFileSync(path.join(__dirname, '../../replay/static', file), 'utf8');
  const context = vm.createContext({ document, window: { addEventListener() {} }, ...globals });
  // Call handlers directly without starting the browser's network loops.
  vm.runInContext(source.replace(/(?:poll|follow)\(\);\s*$/, ''), context);
  return (source) => vm.runInContext(source, context);
}

{
  const elements = new Map();
  const element = () => ({
    hidden: true,
    addEventListener() {},
    setAttribute() {},
    querySelector() { return element(); },
    querySelectorAll() { return []; },
  });
  const image = (src) => ({
    src,
    hasAttribute(name) { return this[name] !== undefined; },
    removeAttribute(name) { delete this[name]; },
  });
  const qr = image('/qr.svg'), camera = image('/stream/table/live');
  const main = element();
  main.querySelector = () => camera;
  elements.set('#main', main);
  for (const selector of ['#inset', '#side']) {
    elements.set(selector, { querySelector: () => image(undefined) });
  }
  const run = load('screen.js', {
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, element());
      return elements.get(selector);
    },
    querySelectorAll: () => [qr, camera],
    addEventListener() {},
  }, { Intl });
  run('goOffline()');
  assert.equal(qr.src, '/qr.svg');
  assert.equal(camera.src, undefined);
  run(`
    const pocketStatus = { shots: { replay: {
      shot: 2, pocket_events: [{ kind: "pot" }, { kind: "scratch" }],
    } } };
  `);
  assert.match(run('feedPanel({ connected: true }, pocketStatus, "table").caption'), /Likely pot · Likely scratch$/);
  assert.doesNotMatch(run('feedPanel({ connected: true }, pocketStatus, "stroke").caption'), /Likely/);
}

{
  let renders = 0, reloads = 0;
  const document = {
    querySelector: () => ({ addEventListener() {} }),
    addEventListener() {},
    activeElement: null,
  };
  const run = load('remote.js', document, {
    ResizeObserver: class { observe() {} },
    didRender: () => { renders += 1; },
    location: { reload() { reloads += 1; } },
  });
  run(`render = didRender;
    started = "same";
    const result = { started, version: 5, settings: 2, state: "idle", game_over: true };
    show(result);
    show({ ...result, game_over: false });
    // The state version does not advance when the result expires.
    show(result);
    show({ ...result, version: 4, game_over: false });
    show({ ...result, settings: 1, game_over: false });
  `);
  assert.equal(renders, 2);
  assert.equal(run('view.game_over'), false);
  assert.equal(run('view.version'), 5);
  run('show({ ...result, started: "different" })');
  assert.equal(reloads, 1);
  run(`
    const bracket = { ...result, version: 6, game_over: false, tournament: { kind: "8-ball" } };
    show(bracket);
    local = "cancel-tournament";
    show({ ...bracket, settings: 3 });
  `);
  assert.equal(run('local'), 'cancel-tournament');
  run('show({ ...bracket, version: 8, settings: 3, tournament: { kind: "9-ball" } })');
  assert.equal(run('local'), null);
  run(`
    const playing = { ...view, state: "playing", version: 9, game: { id: 1, result_only: true, score: null } };
    show(playing);
    local = "end";
    show({ ...playing, version: 10 });
  `);
  assert.equal(run('local'), 'end');
  run('show({ ...playing, version: 12, game: { ...playing.game, id: 2 } })');
  assert.equal(run('local'), null);
}

{
  // Both rack scorecards load as classic scripts on the same phone remote.
  const element = () => ({
    children: [],
    addEventListener() {},
    setAttribute(key, value) { this[key] = value; },
    append(...children) { this.children.push(...children); },
  });
  const context = vm.createContext({
    document: {
      querySelector: element,
      createElement: element,
      addEventListener() {},
    },
    window: { addEventListener() {} },
    ResizeObserver: class { observe() {} },
  });
  const staticFile = (name) => fs.readFileSync(path.join(__dirname, '../../replay/static', name), 'utf8');
  for (const [, file] of staticFile('remote.html').matchAll(/<script src="\/static\/([^"]+)"><\/script>/g)) {
    vm.runInContext(staticFile(file).replace(/follow\(\);\s*$/, ''), context);
  }
  const run = (source) => vm.runInContext(source, context);
  run(`
    view = { kinds: ["8-ball", "9-ball"], rulebooks: { "8-ball": "2026-10-21", "9-ball": "2026-10-21" } };
    const seen = [];
    EightBallRemote.render = () => seen.push("8-ball");
    NineBallRemote.render = () => seen.push("9-ball");
    for (const kind of view.kinds) {
      view.game = { kind, rulebook: view.rulebooks[kind], today: [0, 0], score: { rack: {} } };
      renderPlaying(null, null);
    }
  `);
  assert.equal(run('seen.join(",")'), '8-ball,9-ball');
  assert.equal(run('gameOptions().map((option) => option.label).join(",")'),
    'WPA 8-ball,Casual 8-ball,WPA 9-ball,Casual 9-ball');
  run(`
    view.game = {
      kind: "8-ball", players: [{ id: 1, name: "Ana" }, { id: 2, name: "Bor" }],
      today: [0, 0], score: null, result_only: true,
    };
    const box = document.createElement("main");
    const actions = document.createElement("footer");
    renderPlaying(box, actions);
    const resultAction = actions.children[0].children[0].textContent;
    local = "end";
    box.children = [];
    renderPlaying(box, actions);
    const firstWinner = box.children[1].children[0].textContent;
  `);
  assert.equal(run('resultAction'), 'Record result');
  assert.equal(run('firstWinner'), 'Ana won');
  assert.equal(run('gameChoice("result-8-ball").result_only'), true);
}

{
  const elements = new Map();
  const element = () => ({
    children: [],
    events: {},
    dataset: {},
    focus() {},
    addEventListener(event, handler) { this.events[event] = handler; },
    setAttribute(key, value) { this[key] = value; },
    append(...children) { this.children.push(...children); },
  });
  const buttonWithText = (parent, text) => parent.children.find(
    (child) => child.children?.[0]?.textContent === text,
  );
  const box = element(), actions = element();
  const startButton = () => buttonWithText(actions.children[0], 'Start tournament');
  const gameType = () => box.children[0].children[1];
  const playerLabels = () => box.children.at(-1).children;
  const run = load('remote.js', {
    createElement: element,
    activeElement: null,
    addEventListener() {},
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, element());
      return elements.get(selector);
    },
  }, { ResizeObserver: class { observe() {} }, box, actions });
  run(`
    view = { version: 1, settings: 0, state: "idle", kinds: ["8-ball", "9-ball"], players: [] };
    render = () => {
      box.children = [];
      actions.children = [];
      if (view.state === "idle") renderIdle(box, actions);
    };
    newId = () => "test-command";
    const commands = [];
    request = async (url, options) => {
      const command = JSON.parse(options.body);
      commands.push(command);
      const players = command.action === "add_tournament_player"
        ? [...view.players, { id: view.players.length + 1, name: command.name }]
        : view.players;
      const state = command.action === "start_tournament" ? "playing" : "idle";
      return { ok: true, data: { ok: true, view: { ...view, players, state, version: view.version + 1 } } };
    };
    render();
  `);

  const tournament = buttonWithText(actions, 'New tournament');
  assert.equal(tournament.disabled, false);
  tournament.events.click();
  const kind = gameType();
  assert.equal(kind.value, 'result-8-ball');
  kind.value = 'result-9-ball';
  kind.events.change();
  assert.equal(startButton().disabled, true);

  const addPlayer = async (name) => {
    buttonWithText(box, 'Add player').events.click();
    const form = box.children.find((child) => child.className === 'name');
    form.children[0].value = name;
    form.events.submit({ preventDefault() {} });
    await new Promise(setImmediate);
    assert.equal(run('local'), 'tournament');
  };

  (async () => {
    await addPlayer('Ana');
    const ana = playerLabels()[0].children[0];
    ana.checked = true;
    ana.events.change();
    await addPlayer('Bor');
    assert.equal(gameType().value, 'result-9-ball');
    const [[first, firstName], [second, secondName]] = playerLabels().map((label) => label.children);
    assert.equal(firstName, 'Ana');
    assert.equal(first.checked, true);
    assert.equal(secondName, 'Bor');
    assert.equal(second.checked, false);
    second.checked = true;
    second.events.change();
    assert.equal(startButton().disabled, false);
    startButton().events.click();
    await new Promise(setImmediate);
    assert.equal(run('JSON.stringify(commands.map(({ action }) => action))'),
      '["add_tournament_player","add_tournament_player","start_tournament"]');
    assert.equal(run('view.state'), 'playing');
    assert.equal(run('local'), null);
    assert.equal(run('commands.at(-1).kind'), '9-ball');
    assert.equal(run('commands.at(-1).result_only'), true);
    assert.equal(run('commands.at(-1).players.join(",")'), '1,2');
    run(`renderTournament = () => {};
      show({ ...view, state: "idle", version: view.version + 1 });
      local = "tournament-add";
      show({ ...view, tournament: { winner: null, rounds: [] }, version: view.version + 1 });`);
    assert.equal(run('local'), null);
  })().catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
