// Sound effects and animations on the table screen (issue #33): a pot, a foul, the turn passing, a replay starting
// and a game won. screen.js compares each status with the one before (`Effects.changes`), then plays the sounds
// and starts the animations on the strip it has just drawn.
//
// The sounds are made by the browser (Web Audio), so there are no sound files to keep: a pot clicks, drops and
// dings, a foul gets the sad trombone, a replay rewinds and a win gets a brass fanfare. They only play while the
// sound switch on the remote is on: it is an open-plan office (decision record 0003, point 8). A sound file of
// your own in the table PC's sounds folder, such as foul.mp3, plays instead of the built-in one (sounds.py).
//
// The animations always run, but are over within a second, so they never hold up the next replay. A screen set
// to reduce motion gets none (screen.css).
//
// `Effects.changes` is also loaded by tests/js/test_effects.js, outside a browser.
"use strict";

const Effects = (() => {
  // --- what changed between two statuses

  // The events between two statuses of the same server run, in the order to show them. `side` is 0 or 1: the
  // player's place in the game, the same as their box on the strip. A snooker pot also has the ball's points
  // and colour, from the kind's `rules` in the status.
  function changes(prev, next) {
    if (!prev || !next || prev.started !== next.started) return [];
    const out = [];
    const before = prev.shots.replay;
    const now = next.shots.replay;
    if (now && (!before || before.started_at !== now.started_at)) out.push({ type: "replay" });

    const pt = prev.table;
    const nt = next.table;
    const pg = pt.state === "playing" ? pt.game : null;
    const ng = nt.state === "playing" ? nt.game : null;
    if (pg?.score && ng?.score && pg.id === ng.id) {
      const side = (player) => ng.players.findIndex((p) => p.id === player);
      const oldTap = pg.score.last_tap;
      const tap = ng.score.last_tap;
      // Tap ids only go up, so an older last tap means one was taken back (Undo): nothing to celebrate.
      if (tap && tap.action !== "swap" && (!oldTap || tap.id > oldTap.id)) {
        const event = { type: tap.action, side: side(tap.player), ball: tap.ball };
        const ball = tap.ball && (nt.rules?.[ng.kind]?.balls || []).find((b) => b.ball === tap.ball);
        if (ball) Object.assign(event, { points: ball.points, colour: ball.colour });
        out.push(event);
      }
      const oldEvent = pg.score.rack?.last_event;
      const event = ng.score.rack?.last_event;
      if (event?.action === "shot" && (!oldEvent || event.id > oldEvent.id)) {
        const shooter = side(event.player);
        if (event.potted.length) out.push({ type: "pot", side: shooter });
        if (event.foul) out.push({ type: "foul", side: shooter });
      }
      ng.score.players.forEach((p, i) => {
        const from = pg.score.players[i].score;
        if (from !== null && p.score > from) out.push({ type: "score", side: i, from, to: p.score });
      });
      if (ng.score.turn !== pg.score.turn && ng.score.turn !== null) out.push({ type: "turn", side: side(ng.score.turn) });
    }
    const last = nt.last;
    if (pg && nt.state === "idle" && nt.game_over && last && last.id === pg.id && last.winner !== null) {
      out.push({ type: "win" });
    }
    if (!pt.sound && nt.sound) out.push({ type: "sound-on" }); // so whoever switched it on hears it works
    return out;
  }

  // --- sounds

  const SOUNDS = { pot, foul: sadTrombone, replay: rewind, win: fanfare, "sound-on": chime };
  const VOLUME = 0.5;
  const ROOM = 0.18; // how much of the sound comes back from the "room", so it doesn't sound flat
  let audio = null;

  function context() {
    if (!audio) {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (!Context) return null;
      audio = new Context();
      const out = audio.createGain();
      out.gain.value = VOLUME;
      out.connect(audio.destination);
      // A little room echo: everything also goes through a short reverb made of fading noise.
      const reverb = audio.createConvolver();
      reverb.buffer = roomEcho(audio, 1.4);
      const wet = audio.createGain();
      wet.gain.value = ROOM;
      out.connect(reverb).connect(wet).connect(audio.destination);
      audio.out = out;
    }
    // A browser may hold sound back until someone has touched the page. The table screen's Edge is started
    // so that it doesn't (scripts/install-app-task.ps1); elsewhere the first key or click lets it through.
    if (audio.state === "suspended") audio.resume().catch(() => {});
    return audio;
  }

  function unlock() {
    context();
  }

  function roomEcho(ctx, seconds) {
    const length = Math.ceil(ctx.sampleRate * seconds);
    const buffer = ctx.createBuffer(2, length, ctx.sampleRate);
    for (let c = 0; c < 2; c++) {
      const data = buffer.getChannelData(c);
      for (let i = 0; i < length; i++) data[i] = (Math.random() * 2 - 1) * (1 - i / length) ** 3;
    }
    return buffer;
  }

  // Noise of `length` seconds, for clicks, whooshes and the cymbal.
  function noise(ctx, length) {
    const buffer = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * length), ctx.sampleRate);
    const data = buffer.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    return source;
  }

  // One note: a wave at `freq` Hz from `at` seconds from now, quickly up to `level` and then dying away.
  function tone(ctx, { type = "sine", freq, to = null, at = 0, length, level, into = ctx.out }) {
    const t = ctx.currentTime + at;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    if (to) osc.frequency.exponentialRampToValueAtTime(to, t + length);
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(level, t + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + length);
    osc.connect(gain).connect(into);
    osc.start(t);
    osc.stop(t + length + 0.05);
  }

  // A click of `length` seconds, filtered around `freq` Hz: balls touching, or a ball rattling in the pocket.
  function click(ctx, { at = 0, freq, level, length = 0.04, q = 4 }) {
    const t = ctx.currentTime + at;
    const source = noise(ctx, length);
    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = freq;
    filter.Q.value = q;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(level, t);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + length);
    source.connect(filter).connect(gain).connect(ctx.out);
    source.start(t);
  }

  // A brass note: two buzzing waves a hair apart, through a filter that opens as the note is blown and closes
  // again (the "wah"; `wahs` of them over the note). `glide` slides it to another pitch, `vibrato` (Hz) makes
  // it wobble more and more as it is held.
  function brass(ctx, { freq, at = 0, length, level, bright = 2200, glide = null, vibrato = 0, wahs = 1 }) {
    const t = ctx.currentTime + at;
    const filter = ctx.createBiquadFilter();
    filter.type = "lowpass";
    filter.Q.value = 6;
    const step = length / wahs;
    filter.frequency.setValueAtTime(300, t);
    for (let w = 0; w < wahs; w++) {
      filter.frequency.linearRampToValueAtTime(bright, t + w * step + Math.min(0.08, step / 3));
      filter.frequency.linearRampToValueAtTime(500, t + (w + 1) * step);
    }
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(level, t + 0.04);
    gain.gain.setValueAtTime(level, t + length * 0.7);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + length);
    filter.connect(gain).connect(ctx.out);
    for (const detune of [-6, 6]) {
      const osc = ctx.createOscillator();
      osc.type = "sawtooth";
      osc.detune.value = detune;
      osc.frequency.setValueAtTime(freq, t);
      if (glide) osc.frequency.exponentialRampToValueAtTime(glide, t + length);
      if (vibrato) {
        const lfo = ctx.createOscillator();
        const depth = ctx.createGain();
        lfo.frequency.value = 5.5;
        depth.gain.setValueAtTime(0, t);
        depth.gain.linearRampToValueAtTime(vibrato, t + length * 0.4);
        lfo.connect(depth).connect(osc.frequency);
        lfo.start(t);
        lfo.stop(t + length + 0.05);
      }
      osc.connect(filter);
      osc.start(t);
      osc.stop(t + length + 0.05);
    }
  }

  // How much higher a pot sounds for a snooker ball: a semitone for every point over a red's one (a black is
  // half an octave up). 1 for a pool ball.
  function potPitch(event) {
    return 2 ** (((event.points || 1) - 1) / 12);
  }

  // A ball potted: the click of the cue ball on it, the knock as it drops into the pocket and a little rattle,
  // then a bright "ding-ding". In snooker the ding is a step higher for every point the ball is worth.
  function pot(ctx, event = {}) {
    click(ctx, { freq: 3200, level: 1.0, length: 0.03 });
    tone(ctx, { freq: 2900, length: 0.05, level: 0.15 });
    tone(ctx, { freq: 160, to: 55, at: 0.16, length: 0.22, level: 0.6 });
    click(ctx, { at: 0.16, freq: 400, level: 0.5, length: 0.08, q: 1 });
    [0.26, 0.31, 0.35].forEach((at, i) => click(ctx, { at, freq: 1400 - i * 200, level: 0.25 - i * 0.06 }));
    const up = potPitch(event);
    tone(ctx, { type: "triangle", freq: 1318.5 * up, at: 0.42, length: 0.25, level: 0.16 });
    tone(ctx, { type: "triangle", freq: 1975.5 * up, at: 0.5, length: 0.45, level: 0.14 });
  }

  // A foul: the sad trombone. Three notes stepping down, "wah, wah, wah", then a long last one that sags and
  // wobbles, "waaaah".
  function sadTrombone(ctx) {
    [293.66, 277.18, 261.63].forEach((freq, i) => {
      brass(ctx, { freq, at: i * 0.42, length: 0.38, level: 0.32, bright: 1400 });
    });
    brass(ctx, { freq: 246.94, glide: 233.08, at: 1.26, length: 1.5, level: 0.32, bright: 1400, vibrato: 7, wahs: 4 });
  }

  // A replay starts (0003 point 8): a tape rewinding, "zzzip" upwards, and a bell note as it lands.
  function rewind(ctx) {
    const t = ctx.currentTime;
    const source = noise(ctx, 0.45);
    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.Q.value = 8;
    filter.frequency.setValueAtTime(300, t);
    filter.frequency.exponentialRampToValueAtTime(5000, t + 0.4);
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(1.6, t + 0.3);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.45);
    source.connect(filter).connect(gain).connect(ctx.out);
    source.start(t);
    tone(ctx, { type: "square", freq: 140, to: 900, length: 0.4, level: 0.12 });
    tone(ctx, { freq: 1568, at: 0.42, length: 0.6, level: 0.24 });
  }

  // The sound switch turned on: two soft bell notes, so whoever switched it on hears that it works.
  function chime(ctx) {
    tone(ctx, { freq: 1046.5, length: 0.5, level: 0.28 });
    tone(ctx, { freq: 1568, at: 0.12, length: 0.7, level: 0.22 });
  }

  // A game won: a brass fanfare, "ta-ta-ta, ta, ta, taaa", ending on a big held chord with a cymbal.
  function fanfare(ctx) {
    const loud = { level: 0.26, bright: 3000 };
    [0, 0.14, 0.28].forEach((at) => brass(ctx, { freq: 392, at, length: 0.12, ...loud })); // G
    brass(ctx, { freq: 311.13, at: 0.42, length: 0.3, ...loud }); // E flat
    brass(ctx, { freq: 349.23, at: 0.72, length: 0.3, ...loud }); // F
    for (const freq of [392, 493.88, 587.33, 783.99]) {
      brass(ctx, { freq, at: 1.02, length: 1.4, level: 0.16, bright: 3200, vibrato: 4 }); // G major chord
    }
    const t = ctx.currentTime + 1.02;
    const cymbal = noise(ctx, 1.6);
    const high = ctx.createBiquadFilter();
    high.type = "highpass";
    high.frequency.value = 6000;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.25, t);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 1.6);
    cymbal.connect(high).connect(gain).connect(ctx.out);
    cymbal.start(t);
  }

  // --- sound files of your own (sounds.py): fetched once, then played as they are, without the room echo

  const loaded = new Map(); // address -> promise of the decoded sound, or of null if it could not be read
  const RETRY_MS = 30000; // a file that could not be read is tried again after this long, not on every look

  function load(ctx, url) {
    if (!loaded.has(url)) {
      const sound = fetch(url)
        .then((response) => {
          if (!response.ok) throw new Error(`status ${response.status}`);
          return response.arrayBuffer();
        })
        .then((bytes) => ctx.decodeAudioData(bytes))
        .catch((error) => {
          console.warn(`Sound ${url} could not be played (${error.message}); using the built-in one.`);
          setTimeout(() => loaded.delete(url), RETRY_MS); // maybe it was only being copied in, or the PC was busy
          return null;
        });
      loaded.set(url, sound);
    }
    return loaded.get(url);
  }

  // `rate` above 1 plays the file higher (and a little quicker), like a record sped up.
  async function playFile(ctx, url, fallback, rate = 1) {
    const sound = await load(ctx, url);
    if (ctx.state !== "running") return; // muted meanwhile: see allowed()
    if (!sound) {
      fallback();
      return;
    }
    const source = ctx.createBufferSource();
    source.buffer = sound;
    source.playbackRate.value = rate;
    const gain = ctx.createGain();
    gain.gain.value = VOLUME;
    source.connect(gain).connect(ctx.destination);
    source.start();
  }

  // Fetch the files ahead, so the first foul doesn't wait for one. Only once sound is on: nothing to fetch
  // for a screen that stays quiet. The screen calls this on every status, so it only acts when the files
  // change (a file that fails to load is tried again when it is next played).
  let preloaded = null;
  function preload(files) {
    const key = JSON.stringify(files || {});
    if (key === preloaded) return;
    preloaded = key;
    const ctx = files && Object.keys(files).length ? context() : null;
    if (ctx) for (const url of Object.values(files)) load(ctx, url);
  }

  const ALLOWED_WAIT_MS = 300;

  // Whether the browser lets the page make sound now. While it doesn't (no click on the page yet, and Edge not
  // started with --autoplay-policy), the audio clock stands still: sounds scheduled then would all play at
  // once on the first click. So they are dropped instead. A context that was just made may take a moment to
  // start, which is what the short wait is for.
  function allowed(ctx) {
    if (ctx.state === "running") return Promise.resolve(true);
    const started = ctx.resume().then(
      () => ctx.state === "running",
      () => false,
    );
    const late = new Promise((resolve) => setTimeout(() => resolve(false), ALLOWED_WAIT_MS));
    return Promise.race([started, late]);
  }

  // Play the sounds for `events`: the file of your own for that moment if there is one (`files`, from the
  // status), else the built-in sound. Nothing plays while the browser keeps the page quiet (see allowed()).
  async function play(events, files = {}) {
    const wanted = events.filter((e) => e.type in SOUNDS);
    if (!wanted.length) return;
    const ctx = context();
    if (!ctx || !(await allowed(ctx))) return;
    for (const e of wanted) {
      const builtIn = () => SOUNDS[e.type](ctx, e);
      if (files[e.type]) playFile(ctx, files[e.type], builtIn, e.type === "pot" ? potPitch(e) : 1);
      else builtIn();
    }
  }

  // --- animations

  // Start a CSS animation again from the beginning, even if the class is still on from the last time.
  function restart(node, cls) {
    if (!node) return;
    node.classList.remove(cls);
    void node.offsetWidth; // makes the browser notice the class was gone
    node.classList.add(cls);
    const done = (event) => {
      if (event.target !== node) return; // the end of an animation inside it, such as the score's
      node.classList.remove(cls);
      node.removeEventListener("animationend", done);
    };
    node.addEventListener("animationend", done);
  }

  const COUNT_MS = 400;

  // A score going up: it counts up (a snooker black is 7 points) and pops.
  function countUp(node, from, to) {
    if (!node) return;
    restart(node, "bump");
    if (to - from <= 1 || reducedMotion()) return;
    const begin = performance.now();
    const step = (now) => {
      const done = Math.min(1, (now - begin) / COUNT_MS);
      node.textContent = String(Math.round(from + (to - from) * done));
      if (done < 1 && node.isConnected) requestAnimationFrame(step);
    };
    node.textContent = String(from);
    requestAnimationFrame(step);
  }

  // A potted ball dropping out of sight past the player's score: in its colour in snooker.
  function dropBall(box, colour) {
    if (!box || reducedMotion()) return;
    const drop = document.createElement("span");
    drop.className = "drop";
    if (colour) drop.style.setProperty("--ball", colour);
    box.append(drop);
    drop.addEventListener("animationend", () => drop.remove(), { once: true });
  }

  function reducedMotion() {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  if (typeof document !== "undefined") {
    document.addEventListener("keydown", unlock);
    document.addEventListener("click", unlock);
  }

  return { changes, play, preload, restart, countUp, dropBall };
})();

if (typeof module === "object") module.exports = Effects; // for tests/js/test_effects.js (Node)
