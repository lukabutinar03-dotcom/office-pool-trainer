// Phone scorecard for one WPA 9-ball rack. The server adjudicates confirmed inputs.
const NineBallRemote = (() => {
  "use strict";

  let rackDraft;
  let rackHistoryOpen = false;

  const NINE_BALL_FOULS = [
    ["cue_ball", "Cue-ball scratch or off the table"],
    ["wrong_ball", "Wrong ball first"],
    ["no_rail", "No rail after contact"],
    ["placement", "Cue ball outside the break area"],
    ["double_hit", "Double hit"],
    ["other", "Other foul"],
  ];

  function rackCommand(game, ruling, detail = {}) {
    return send("rack", { ...detail, game: game.id, revision: game.score.rack.revision, ruling });
  }

  function rackReplay(game, replay) {
    return send("rack_replay", { game: game.id, replay }, true);
  }

  function rackBallPicker(label, balls, selected, unavailable) {
    const field = el("fieldset", {}, el("legend", { textContent: label }));
    const chips = el("div", { className: "chips" });
    for (const n of balls) {
      const b = button(String(n), () => {
        if (selected.has(n)) selected.delete(n);
        else selected.add(n);
        render();
      }, { disabled: unavailable.has(n), key: `${label}-${n}` });
      b.setAttribute("aria-label", `${label} ${n}`);
      b.setAttribute("aria-pressed", String(selected.has(n)));
      chips.append(b);
    }
    field.append(chips);
    return field;
  }

  function rackSelect(label, choices, value, onChange, key) {
    const select = el("select", { id: key, "data-focus-key": key });
    for (const [option, text] of choices) {
      select.append(el("option", { value: option, textContent: text }));
    }
    select.value = value;
    select.addEventListener("change", () => { onChange(select.value); render(); });
    return el("div", { className: "shot-field" }, el("label", { htmlFor: key, textContent: label }), select);
  }

  function rackShotForm(game, actions) {
    const r = game.score.rack;
    if (rackDraft?.game !== game.id || rackDraft.revision !== r.revision) {
      rackDraft = {
        game: game.id, revision: r.revision, first: "", rails: "", foul: "",
        pocketed: new Set(), off_table: new Set(), replay: null, offTableOpen: false, replayOpen: false,
      };
    }
    const draft = rackDraft;
    const isBreak = !game.score.shots;
    const form = el("section", { className: "shot-form", "aria-label": "Shot result" });
    form.append(el("h2", { textContent: r.push_declared ? "Record push-out" : "Record shot" }));
    const scratch = button("Scratch", () => { draft.foul = draft.foul === "cue_ball" ? "" : "cue_ball"; render(); },
      { key: "rack-scratch" });
    scratch.setAttribute("aria-pressed", String(draft.foul === "cue_ball"));
    const quickActions = el("div", { className: "row" }, scratch);
    if (!r.push_declared && !draft.pocketed.size && !draft.off_table.size
        && !draft.first && !draft.foul && !draft.rails) {
      quickActions.append(button(isBreak ? "Legal dry break" : "Legal miss", () => rackCommand(game, "shot", {
        first: r.target, rails: isBreak ? 4 : 1, pocketed: [], off_table: [], replay: draft.replay,
      }), { key: "rack-legal-miss" }));
    }
    form.append(rackBallPicker("Pocketed balls", r.remaining, draft.pocketed, draft.off_table), quickActions);
    if (!r.push_declared) {
      form.append(rackSelect("First contact", [
        ["", "Choose a ball"], ["none", "No contact"],
        ...r.remaining.map((n) => [String(n), String(n)]),
      ], draft.first, (value) => { draft.first = value; }, "rack-first"));
    }

    const fouls = NINE_BALL_FOULS.filter(([key]) =>
      (isBreak || key !== "placement") && (!r.push_declared || !["wrong_ball", "no_rail"].includes(key)));
    form.append(rackSelect("Called foul", [["", "None"], ...fouls], draft.foul,
      (value) => { draft.foul = value; }, "rack-foul"));
    const offTable = el("details", { open: draft.offTableOpen },
      el("summary", { textContent: "Object balls driven off the table", "data-focus-key": "rack-off-table" }),
      rackBallPicker("Off table", r.remaining, draft.off_table, draft.pocketed));
    offTable.addEventListener("toggle", () => { draft.offTableOpen = offTable.open; });
    form.append(offTable);

    const railRequired = !r.push_declared && !draft.pocketed.size && !draft.off_table.size
      && !draft.foul && (draft.first === "" || Number(draft.first) === r.target);
    if (railRequired) {
      const options = isBreak
        ? [["", "Choose an outcome"], ["4", "Four or more"], ["0", "Fewer than four"]]
        : [["", "Choose an outcome"], ["1", "Yes"], ["0", "No"]];
      form.append(rackSelect(
        isBreak ? "Object balls that reached a rail on the break" : "A ball reached a rail after contact",
        options, draft.rails, (value) => { draft.rails = value; }, "rack-rails",
      ));
    }
    if (r.candidates.length) {
      const footage = el("details", { open: draft.replayOpen },
        el("summary", { textContent: "Camera replay", "data-focus-key": "rack-replay-details" }),
        el("div", { className: "shot-form-fields" },
          rackSelect("Attach detected replay", [
            ["", "No replay attached"],
            ...r.candidates.map((key, index) => [key, `Detection ${index + 1}`]),
          ], draft.replay || "", (value) => { draft.replay = value || null; }, "rack-replay"),
          button("Review detection", () => rackReplay(game, draft.replay || r.candidates.at(-1)),
            { cls: "quiet", key: "rack-review" })));
      footage.addEventListener("toggle", () => { draft.replayOpen = footage.open; });
      form.append(footage);
    }
    const hasContact = r.push_declared || draft.first !== "" || draft.foul || draft.off_table.size;
    const ready = hasContact && (!railRequired || draft.rails !== "");
    actions.append(button("Confirm shot", () => rackCommand(game, "shot", {
      ...(draft.first !== "" && !r.push_declared ? { first: Number(draft.first) || null } : {}),
      pocketed: [...draft.pocketed], off_table: [...draft.off_table],
      ...(railRequired ? { rails: Number(draft.rails) } : {}),
      foul: draft.foul || null, replay: draft.replay,
    }), { cls: "go", disabled: !ready }));
    return form;
  }

  async function undoRackAction(game) {
    const r = game.score.rack;
    const last = r.history.at(-1);
    const answer = await rackCommand(game, "undo", { event: r.last_action.id });
    const updated = answer?.view?.game;
    if (!answer?.ok || r.last_action.action !== "shot" || updated?.id !== game.id
        || updated.score.rack.revision !== view.game?.score.rack?.revision) return;
    const result = last.result;
    rackDraft = {
      game: updated.id, revision: updated.score.rack.revision,
      first: result.first === null ? "none" : String(result.first),
      pocketed: new Set(result.pocketed), off_table: new Set(result.off_table),
      rails: String(result.rails), foul: result.foul || "", replay: result.replay,
      offTableOpen: result.off_table.length > 0, replayOpen: Boolean(result.replay),
    };
    render();
  }

  function rackHistory(game) {
    const r = game.score.rack;
    if (!r.history.length) return null;
    const list = el("ol");
    for (const shot of r.history) {
      list.append(el("li", {},
        el("p", { textContent: `${shot.name} · ${shot.text}${shot.spot_nine ? " · Spot the 9-ball" : ""}` }),
        shot.result.replay ? button("Replay on table screen", () => rackReplay(game, shot.result.replay),
          { cls: "quiet", key: `rack-replay-${shot.id}` }) : null));
    }
    const history = el("details", { className: "rack-history", open: rackHistoryOpen },
      el("summary", { textContent: `Shot history (${r.history.length})` }), list);
    history.addEventListener("toggle", () => { rackHistoryOpen = history.open; });
    return history;
  }

  function renderNineBall(box, actions, game) {
    const r = game.score.rack;
    if (local === "end" && !r.winner) {
      box.append(el("h2", { textContent: "End rack" }));
      for (const p of game.players) {
        box.append(button(`${p.name} concedes`, () => rackCommand(game, "concede", { player: p.id })));
      }
      box.append(button("Abandon rack", () => rackCommand(game, "abandon"), { cls: "end" }),
        button("Return to rack", () => { local = null; render(); }, { cls: "quiet" }));
      return;
    }
    box.append(scoreBoard(game));
    const status = el("section", { className: "rack-status", "aria-label": "Rack ruling" },
      el("p", { className: "rulebook", textContent: `WPA ${r.edition}` }));
    if (r.winner) {
      status.append(el("strong", { textContent: `${nameOf(r.winner)} wins the rack` }));
      actions.append(button("Save rack result", () => rackCommand(game, "save"), { cls: "go" }));
    } else {
      const target = r.push_declared ? "Push-out declared" : `First contact · ${r.target}-ball`;
      status.append(el("strong", { textContent: target }));
      if (r.ball_in_hand) {
        const location = r.ball_in_hand === "head_string" ? "above the head string" : "anywhere on the table";
        status.append(el("p", { textContent: `${nameOf(game.score.turn)} has ball in hand ${location}` }));
      }
      if (!game.score.shots) {
        status.append(el("p", { textContent: "Rack a diamond with the 1 at the front and the 9 in the center on the foot spot." }));
      }
    }
    const last = r.history.at(-1);
    if (last) {
      let text = last.text;
      if (last.push_out && !last.foul && !r.push_choice) {
        text = `Legal push-out · ${nameOf(game.score.turn)} takes the next shot`;
      }
      status.append(el("p", { textContent: `${last.name} · ${text}` }));
    }
    if (last?.spot_nine && !r.winner) status.append(el("strong", { textContent: "Spot the 9-ball" }));
    box.append(status);
    if (r.push_choice) {
      box.append(el("h2", { textContent: `${nameOf(game.score.turn)} chooses who shoots` }),
        el("div", { className: "row" },
          button("Take the shot", () => rackCommand(game, "take")),
          button("Hand it back", () => rackCommand(game, "hand_back"))));
    } else if (!r.winner) {
      if (r.needs_warning) {
        box.append(button(`Record two-foul warning for ${nameOf(game.score.turn)}`,
          () => rackCommand(game, "warn"), { cls: "foul" }));
      } else if (r.warned) {
        box.append(el("p", { textContent: `Two-foul warning given to ${nameOf(game.score.turn)}` }));
      }
      if (r.push_available && !r.push_declared) {
        box.append(button("Declare push-out before shooting", () => rackCommand(game, "push_out")));
      }
      box.append(rackShotForm(game, actions));
    }
    if (r.last_action) {
      box.append(button(r.last_action.action === "shot" ? "Undo last shot" : "Undo last decision",
        () => undoRackAction(game), { cls: "quiet", key: "rack-undo" }));
    }
    const history = rackHistory(game);
    if (history) box.append(history);
    box.append(shotButtons());
    if (!r.winner) box.append(button("End rack", () => { local = "end"; render(); }, { cls: "end" }));
  }

  return { render: renderNineBall };
})();
