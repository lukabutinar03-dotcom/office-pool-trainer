"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "../../replay/static/start.html"), "utf8");
const script = new vm.Script(html.match(/<script>([\s\S]*?)<\/script>/)[1]);

for (const [server, expectedPort] of [
  [null, 8000],
  ["http://localhost:9000", 9000],
  ["http://localhost:65535/", 65535],
  ["http://localhost:65536", 8000],
  ["https://localhost:9000", 8000],
  ["http://example.test:9000", 8000],
]) {
  const search = server === null ? "" : `?${new URLSearchParams({ server })}`;
  const origin = `http://localhost:${expectedPort}`;
  let probe, destination, retry;
  script.runInNewContext({
    URL,
    URLSearchParams,
    location: { search, replace: (url) => { destination = url; } },
    Image: class { constructor() { probe = this; } },
    setTimeout: (callback, delay) => {
      assert.equal(delay, 1000);
      retry = callback;
    },
  });
  assert.equal(probe.src.split("?t=")[0], `${origin}/static/favicon.svg`);
  assert.equal(destination, undefined);
  const firstProbe = probe;
  probe.onerror();
  retry();
  assert.notEqual(probe, firstProbe);
  probe.onload();
  assert.equal(destination, `${origin}/screen`);
}
