'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element extends EventTarget {
  constructor(children = {}) {
    super();
    this.children = children;
  }
  querySelector(selector) { return this.children[selector] ?? new Element(); }
  setAttribute(name, value) { this[name] = value; }
  append(...items) { (this.items ??= []).push(...items); }
  replaceChildren() { this.items = []; }
  showModal() { this.open = true; }
}

const video = Object.assign(new Element(), { playbackRate: 1, hidden: true });
const buttons = ['0.25', '0.5', '0.75', '1'].map((speed) =>
  Object.assign(new Element(), { dataset: { speed } })
);
const speeds = Object.assign(new Element(), { hidden: true, querySelectorAll: () => buttons });
const player = new Element({ video, '.replay-speed': speeds });
const document = new Element({ '#saved-player': player });
const source = fs.readFileSync(path.join(__dirname, '../../replay/static/screen.js'), 'utf8');
vm.runInNewContext(source.replace(/poll\(\);\s*$/, ''), { document, window: new Element() });

video.dispatchEvent(new Event('loadeddata'));
assert.equal(speeds.hidden, true);
player.open = true;
video.dispatchEvent(new Event('loadeddata'));
assert.equal(speeds.hidden, false);

for (const button of buttons) {
  button.dispatchEvent(new Event('click'));
  assert.equal(video.playbackRate, Number(button.dataset.speed));
  video.dispatchEvent(new Event('ratechange'));
  assert.deepEqual(buttons.filter((option) => option['aria-pressed'] === 'true'), [button]);
}

// Native video controls can also change the rate.
video.playbackRate = 0.5;
video.dispatchEvent(new Event('ratechange'));
assert.deepEqual(buttons.filter((option) => option['aria-pressed'] === 'true'), [buttons[1]]);

async function testSelectionExport() {
  const list = new Element();
  list.querySelectorAll = () => list.items.flatMap((item) => item.items[0].items).filter((box) => box.checked);
  const exportButton = new Element();
  const dialog = new Element({ ul: list, '.export-selected': exportButton });
  const page = new Element({ '#saved-replays': dialog, '#saved-player': player });
  const requests = [];
  const links = [];
  let releaseOldList;
  const oldList = new Promise((resolve) => { releaseOldList = resolve; });
  page.createElement = (tag) => {
    const element = new Element();
    if (tag === 'a') element.click = () => links.push(element.download);
    return element;
  };
  const context = vm.createContext({
    document: page,
    window: new Element(),
    URL: { createObjectURL: () => 'blob:game' },
    setTimeout: () => {},
    fetch: async (url, options) => {
      requests.push({ url, options });
      if (requests.length === 1) return oldList;
      return {
        ok: true,
        json: async () => [3, 2, 1].map((id) => ({
          id, recorded_at: 1700000000, duration: 1, is_break: id === 2, is_last_shot: id === 1,
        })),
        blob: async () => ({}),
      };
    },
  });
  vm.runInContext(source.replace(/poll\(\);\s*$/, ''), context);
  const firstOpen = vm.runInContext('openSavedReplays()', context);
  dialog.open = false;
  await vm.runInContext('openSavedReplays()', context);
  releaseOldList({ ok: true, json: async () => [{ id: 2, recorded_at: 1700000000, duration: 1 }] });
  await firstOpen;
  const boxes = list.items.map((item) => item.items[0].items[0]);
  assert.deepEqual(boxes.map((box) => box.value), ['3', '2', '1']);
  const [regular, breakClip, lastShot] = list.items.map((item) => item.items[1]);
  assert.equal(regular.className, 'watch-replay');
  assert.equal(breakClip.className, 'watch-replay break-replay');
  assert.match(breakClip.textContent, /^#2 · Break · /);
  assert.equal(lastShot.className, 'watch-replay last-shot-replay');
  assert.match(lastShot.textContent, /^#1 · Last shot · /);
  boxes[0].checked = true;
  list.dispatchEvent(new Event('change'));
  assert.equal(exportButton.disabled, true);
  boxes[2].checked = true;
  list.dispatchEvent(new Event('change'));
  assert.equal(exportButton.textContent, 'Export selected (2)');
  assert.equal(exportButton.disabled, false);
  exportButton.dispatchEvent(new Event('click'));
  assert.equal(exportButton.disabled, true);
  await new Promise(setImmediate);
  assert.equal(requests[2].url, '/api/shots/saved/export');
  assert.equal(requests[2].options.method, 'POST');
  assert.deepEqual(JSON.parse(requests[2].options.body), [3, 1]);
  assert.deepEqual(links, ['game-replays.mp4']);
  assert.equal(exportButton.disabled, false);
}

testSelectionExport().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
