"use strict";

(() => {
  const endpoint = "/api/game-recordings";
  const open = document.querySelector("#open-game-recordings");
  const dialog = document.querySelector("#game-recordings");
  const toggle = dialog.querySelector("#record-game");
  const trails = dialog.querySelector("#record-replay-trails");
  const message = dialog.querySelector("[role=status]");
  const list = dialog.querySelector("ul");
  const downloadNote = dialog.querySelector("#recording-download-note");
  const indicator = document.querySelector("#game-recording-indicator");
  let state = null;
  let checking = null;
  let changing = false;
  let unavailable = false;
  let names = [];
  let commandError = "";
  let showReplayTrails = trails.checked;

  function renderTrailChoice() {
    trails.disabled = changing || Boolean(state.active);
    trails.checked = state.active ? state.show_replay_trails : showReplayTrails;
  }

  function render(next) {
    state = next;
    open.hidden = false;
    toggle.disabled = changing || next.saving;
    renderTrailChoice();
    toggle.textContent = next.saving ? "Saving…" : next.active ? "Stop recording" : "Start recording";
    message.textContent = commandError || next.error || (next.saving ? "Finishing the MP4…" :
      next.active ? "Recording the table camera." : "Start recording before the break.");
    indicator.textContent = next.error ? "Recording interrupted" :
      next.saving ? "Saving game…" : next.active ? "Recording game" : "";
    indicator.hidden = !indicator.textContent;

    if ("can_download" in next) downloadNote.hidden = next.can_download;
    if (!next.recordings) return;
    const updated = next.recordings.map(({ name }) => name);
    if (updated.length === names.length && updated.every((name, i) => name === names[i])) return;
    names = updated;
    list.replaceChildren(...next.recordings.map(({ name, started_at, partial }) => {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = `${endpoint}/${encodeURIComponent(name)}`;
      link.textContent = `Download ${partial ? "partial " : ""}MP4 · ${new Date(started_at * 1000).toLocaleString()}`;
      item.append(link);
      return item;
    }));
  }

  async function load() {
    try {
      const response = await fetch(`${endpoint}?include_files=${dialog.open}`, { cache: "no-store" });
      if (response.status === 403 || response.status === 404) {
        unavailable = true;
        open.hidden = true;
        return;
      }
      if (!response.ok) throw new Error();
      render(await response.json());
    } catch {
      message.textContent = "Could not check the recording. Reconnecting…";
    }
  }

  function refresh() {
    if (checking || changing || unavailable) return;
    checking = load().finally(() => { checking = null; });
  }

  open.addEventListener("click", () => {
    commandError = "";
    dialog.showModal();
    refresh();
  });

  trails.addEventListener("change", () => { showReplayTrails = trails.checked; });

  toggle.addEventListener("click", async () => {
    if (changing || !state || state.saving) return;
    const active = state.active;
    changing = true;
    toggle.disabled = true;
    renderTrailChoice();
    commandError = "";
    try {
      await checking;
      if (unavailable || state.saving || state.active !== active) return;
      const action = active ? `${active}/stop` : `start?show_replay_trails=${showReplayTrails}`;
      const response = await fetch(`${endpoint}/${action}`, {
        method: "POST",
        headers: { "X-Screen-Control": "1" },
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail);
      render(result);
    } catch (error) {
      commandError = error.message || "Could not change the recording.";
    } finally {
      changing = false;
      toggle.disabled = state.saving;
      renderTrailChoice();
      refresh();
    }
  });

  refresh();
  setInterval(refresh, 1500);
})();
