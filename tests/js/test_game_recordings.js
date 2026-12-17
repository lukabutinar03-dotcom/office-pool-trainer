'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../replay/static/game-recordings.js'), 'utf8');

async function testClickDuringRefresh(initial, updated, label, expectedPost, showTrails = true, canDownload = true) {
  const button = { addEventListener(_, handler) { this.click = handler; } };
  const trails = { checked: true, addEventListener(_, handler) { this.change = handler; } };
  const downloadNote = { hidden: true };
  const dialogContent = {
    '#record-game': button,
    '#record-replay-trails': trails,
    '#recording-download-note': downloadNote,
    '[role=status]': {},
    ul: {},
  };
  const elements = {
    '#open-game-recordings': { addEventListener() {} },
    '#game-recordings': { open: true, querySelector: (selector) => dialogContent[selector] },
    '#game-recording-indicator': {},
  };
  const response = (active) => ({
    ok: true, json: async () => ({ active, saving: false, show_replay_trails: false, can_download: canDownload }),
  });
  const posts = [];
  let poll;
  let releaseRefresh;
  let requests = 0;
  vm.runInNewContext(source, {
    document: { querySelector: (selector) => elements[selector] },
    setInterval: (callback) => { poll = callback; },
    fetch: async (url, options) => {
      if (options.method === 'POST') {
        posts.push(url);
        return response(null);
      }
      requests += 1;
      if (requests === 1) return response(initial);
      if (requests === 2) return new Promise((resolve) => { releaseRefresh = resolve; });
      return response(updated);
    },
  });
  await new Promise(setImmediate);
  assert.equal(button.textContent, label);
  assert.equal(elements['#open-game-recordings'].hidden, false);
  assert.equal(downloadNote.hidden, canDownload);
  assert.equal(trails.disabled, Boolean(initial));
  assert.equal(trails.checked, !initial);
  if (!initial) {
    trails.checked = showTrails;
    trails.change();
  }
  poll();
  const pendingClick = button.click();
  releaseRefresh(response(updated));
  await pendingClick;
  assert.deepEqual(posts, expectedPost ? [`/api/game-recordings/${expectedPost}`] : []);
}

(async () => {
  await testClickDuringRefresh('game-1', null, 'Stop recording');
  await testClickDuringRefresh('game-1', 'game-2', 'Stop recording');
  await testClickDuringRefresh(null, 'game-2', 'Start recording');
  await testClickDuringRefresh('game-1', 'game-1', 'Stop recording', 'game-1/stop');
  await testClickDuringRefresh(null, null, 'Start recording', 'start?show_replay_trails=true');
  await testClickDuringRefresh(null, null, 'Start recording', 'start?show_replay_trails=false', false, false);
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
