function drawBracket(container, tournament, players, currentGame) {
  const names = new Map(players.map(({ id, name }) => [id, name]));
  const add = (parent, tag, text) => {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  };
  container.replaceChildren();
  add(container, "h2", tournament.winner === null
    ? `${tournament.rulebook ? "WPA 8-ball" : tournament.kind} tournament`
    : `Tournament winner · ${names.get(tournament.winner)}`);
  const rounds = add(container, "div", "");
  rounds.className = "tournament-rounds";
  for (const [index, round] of tournament.rounds.entries()) {
    const column = add(rounds, "section", "");
    add(column, "h3", round.length === 1 ? "Final" : `Round ${index + 1}`);
    const matches = add(column, "ul", "");
    for (const { players: [first, second], game, winner } of round) {
      const fixture = second === null
        ? `${names.get(first)} · Bye`
        : `${names.get(first)} vs ${names.get(second)}`;
      const status = second === null ? "" : winner !== null ? ` · ${names.get(winner)} won`
        : game !== null && game === currentGame ? " · Playing" : " · Pending";
      add(matches, "li", fixture + status);
    }
  }
}
