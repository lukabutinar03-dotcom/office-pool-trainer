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
