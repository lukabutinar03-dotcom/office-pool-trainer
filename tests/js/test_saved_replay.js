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
