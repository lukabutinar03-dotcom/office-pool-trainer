-- Expand the shared event vocabulary without changing existing 8-ball events or undo state.
CREATE TABLE rack_events_new (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games (id),
    player_id INTEGER NOT NULL REFERENCES players (id),
    action TEXT NOT NULL CHECK (action IN ('shot', 'choice', 'stalemate', 'push_out', 'take', 'hand_back', 'warn')),
    detail TEXT NOT NULL,
    undone INTEGER NOT NULL DEFAULT 0 CHECK (undone IN (0, 1))
);
INSERT INTO rack_events_new (id, game_id, player_id, action, detail, undone)
SELECT id, game_id, player_id, action, detail, undone FROM rack_events;

DROP TABLE rack_events;
ALTER TABLE rack_events_new RENAME TO rack_events;
CREATE INDEX rack_events_game ON rack_events (game_id, id);

ALTER TABLE shots ADD COLUMN replay_key TEXT;
