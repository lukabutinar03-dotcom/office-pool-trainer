// Confirmed WPA 8-ball scoring on the phone remote.

const EightBallRemote = (() => {
  "use strict";

  const BREAK_CHOICES = {
    accept: "Play the table as it lies",
    head_string: "Take ball in hand above the Head String",
    spot: "Spot the 8-ball and shoot",
    spot_accept: "Spot the 8-ball and play the table as it lies",
    spot_head_string: "Spot the 8-ball and take ball in hand above the Head String",
    rebreak: "Re-rack and break",
    other_rebreak: "Re-rack and let the original shooter break",
  };
  const GROUP_LABELS = { solids: "Solids", stripes: "Stripes" };
  let rackDraft;
  let rackHistoryOpen = false;

  function rackReplay(game, replay) {
    return send("rack_replay", { game: game.id, replay }, true);
  }

  function rackHistory(game) {
    const { history } = game.score.rack;
    if (!history.length) return null;
    const list = el("ol");
    for (const shot of history) {
      const result = [nameOf(shot.player)];
      if (shot.mode === "safety") result.push("Safety");
      if (shot.mode === "called") result.push(`Called ${shot.ball} into ${shot.pocket.replace("-", " ")}`);
      if (shot.potted.length) result.push(`Pocketed ${shot.potted.join(", ")}`);
      if (shot.off.length) result.push(`Off table ${shot.off.join(", ")}`);
      if (shot.foul) result.push(FOUL_KINDS.find(([id]) => id === shot.foul)?.[1] || "Foul");
      if (!shot.potted.length && !shot.off.length && !shot.foul && shot.mode !== "safety") result.push("Miss");
      list.append(el("li", {},
        el("p", { textContent: result.join(" · ") }),
        shot.replay ? button("Replay on table screen", () => rackReplay(game, shot.replay),
          { cls: "quiet", key: `rack-replay-${shot.id}` }) : null));
    }
    const details = el("details", { className: "rack-history", open: rackHistoryOpen },
      el("summary", { textContent: `Shot history (${history.length})` }), list);
    details.addEventListener("toggle", () => { rackHistoryOpen = details.open; });
    return details;
  }

  function rackSelect(label, choices, value, change) {
    const select = el("select", { "aria-label": label, "data-focus-key": label });
    for (const [option, text] of choices) select.append(el("option", { value: option, textContent: text }));
    select.value = value;
    select.addEventListener("change", () => { change(select.value); render(); });
    return el("label", { className: "rack-field" }, label, select);
  }

  function rackBalls(label, available, selected, excluded) {
    const buttons = el("div", { className: "chips" });
    for (const number of available) {
      const b = button(String(number), () => {
        if (selected.has(number)) selected.delete(number);
        else selected.add(number);
        render();
      }, { key: `${label}-${number}`, disabled: excluded.has(number) });
      b.setAttribute("aria-label", `${label} ${number}`);
      b.setAttribute("aria-pressed", String(selected.has(number)));
      buttons.append(b);
    }
    return el("section", { className: "rack-section" }, el("h2", { textContent: label }), buttons);
  }

  function rackGroups(game, rack) {
    const groups = rack.group_balls.map(({ group, remaining }) => {
      const owner = game.players.find((p) => rack.groups[p.id] === group);
      const balls = remaining.join(", ");
      const summary = balls ? `remaining ${balls}` : "cleared";
      return el("p", { textContent: `${owner ? `${owner.name} · ` : ""}${GROUP_LABELS[group]} · ${summary}` });
    });
    return el("section", { className: "rack-section" },
      el("h2", { textContent: Object.keys(rack.groups).length ? "Groups" : "Open table" }), ...groups);
  }

  function renderEightBall(box, actions, game) {
    const { rack, turn } = game.score;
    const key = `${game.id}:${rack.revision}`;
    if (rackDraft?.key !== key) {
      rackDraft = {
        key, potted: new Set(), off: new Set(), showOff: false, foul: "", rails: "",
        mode: "uncalled", ball: "", pocket: "", made: "", replay: "",
      };
    }
    const command = (action, args = {}) => send(action, { game: game.id, revision: rack.revision, ...args });
    const player = nameOf(turn);
    header(`WPA 8-ball · ${game.rulebook}`, rack.winner !== null ? `${nameOf(rack.winner)} won the rack`
      : rack.choices.length ? `${player} chooses` : rack.breaking ? `${player} breaks` : `${player} to shoot`);

    if (rack.notice) box.append(el("p", { textContent: rack.notice }));
    if (local === "end" || local === "stalemate") {
      const end = local === "end";
      box.append(el("p", { textContent: end ? "End this rack without a result?"
        : "Both players agree to a stalemate? Re-rack for the original breaker." }));
      actions.append(
        button("Back to the rack", () => { local = null; render(); }),
        button(end ? "End without a result" : "Confirm stalemate",
          () => end ? send("end", { winner: null }) : command("rack_stalemate"), { cls: "go" }),
      );
      return;
    }

    box.append(rackGroups(game, rack));
    actions.append(button(rack.last_event?.action === "shot" ? "Undo last shot" : "Undo last action",
      () => command("rack_undo"), { disabled: !rack.can_undo, key: "rack-undo" }));
    if (rack.winner !== null) {
      actions.append(button("Save result", () => send("end", { winner: rack.winner }), { cls: "go" }));
    } else if (rack.choices.length) {
      for (const choice of rack.choices) {
        box.append(button(BREAK_CHOICES[choice], () => command("rack_choice", { choice })));
      }
    } else {
      if (rack.placement !== "position") {
        box.append(el("p", { textContent: rack.placement === "anywhere"
          ? "Ball in hand anywhere on the table." : "Ball in hand above the Head String." }));
      }
      renderRackShot(box, actions, game, (shot) => command("rack_shot", { player: turn, ...shot }));
      if (!rack.breaking) {
        box.append(button("Declare stalemate", () => { local = "stalemate"; render(); }, { cls: "quiet" }));
      }
    }
    if (rack.winner === null) {
      box.append(button("End rack", () => { local = "end"; render(); }, { cls: "end" }));
    }
    const history = rackHistory(game);
    if (history) box.append(history);
    box.append(shotButtons());
  }

  function renderRackShot(box, actions, game, submit) {
    const { rack } = game.score;
    const draft = rackDraft;
    const set = (key) => (value) => { draft[key] = value; };
    box.append(rackBalls("Pocketed balls", rack.remaining, draft.potted, draft.off));
    if (draft.showOff) {
      box.append(rackBalls("Balls driven off the table", rack.remaining, draft.off, draft.potted));
    } else {
      box.append(button("Record balls driven off the table", () => { draft.showOff = true; render(); }, { cls: "quiet" }));
    }
    box.append(rackSelect("Foul", [["", "None"], ...FOUL_KINDS.map(([id, label]) =>
      [id, id === "cue_ball" ? "Scratch or cue ball off the table" : label])], draft.foul, set("foul")));

    const dryBreak = rack.breaking && !draft.potted.size && !draft.off.size && !draft.foul;
    if (dryBreak) {
      box.append(rackSelect("Did four or more object balls reach a rail?",
        [["", "Select an answer"], ["yes", "Yes"], ["no", "No"]], draft.rails, set("rails")));
    }
    if (!rack.breaking) {
      box.append(rackSelect("Shot type", [
        ["uncalled", "No explicit call"], ["called", "Called ball and pocket"], ["safety", "Declared safety"],
      ], draft.mode, set("mode")));
    }
    const called = draft.mode === "called";
    const made = called && draft.potted.has(Number(draft.ball));
    if (called) {
      const pockets = [["", "Choose a pocket"], ...rack.pockets.map((p) => [p, p.replace("-", " ")])];
      box.append(
        rackSelect("Called ball", [["", "Choose a ball"], ...rack.targets.map((b) => [b, String(b)])], draft.ball, set("ball")),
        rackSelect("Called pocket", pockets, draft.pocket, set("pocket")),
      );
      if (made) box.append(rackSelect("Pocket where the called ball went in", pockets, draft.made, set("made")));
    }
    if (rack.candidates.length) {
      box.append(rackSelect("Attach detected replay", [
        ["", "No replay attached"],
        ...rack.candidates.map((key, index) => [key, `Detection ${index + 1}`]),
      ], draft.replay, set("replay")));
      if (draft.replay) {
        box.append(button("Review detection", () => rackReplay(game, draft.replay), { cls: "quiet" }));
      }
    }
    const shot = {
      replay: draft.replay || null,
      potted: [...draft.potted], off: [...draft.off], foul: draft.foul || null, mode: draft.mode,
      short_break: dryBreak && draft.rails ? draft.rails === "no" : null,
      ...(called ? { ball: Number(draft.ball), pocket: draft.pocket, made_pocket: made ? draft.made : null } : {}),
    };
    const obvious = rack.targets.filter((ball) => draft.potted.has(ball));
    const quick = draft.mode === "uncalled" && !draft.off.size && !draft.foul && obvious.length === 1;
    const label = quick ? "Record without a made call"
      : !rack.breaking && !draft.potted.size && !draft.off.size && !draft.foul && draft.mode === "uncalled"
        ? "Confirm miss" : "Confirm shot";
    actions.append(button(label, () => submit(shot), {
      cls: quick ? "quiet" : "go",
      disabled: (dryBreak && !draft.rails) || (called && (!draft.ball || !draft.pocket || (made && !draft.made))),
      key: "confirm-rack-shot",
    }));
    if (quick) {
      actions.append(button(`Confirm obvious pot · ${obvious[0]}`, () => submit({
        ...shot, mode: "obvious", ball: obvious[0],
      }), { cls: "go", key: "confirm-obvious" }));
    }
  }

  return { render: renderEightBall };
})();
