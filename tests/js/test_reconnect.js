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
}
