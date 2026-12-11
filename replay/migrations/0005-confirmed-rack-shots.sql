ALTER TABLE games ADD COLUMN rulebook TEXT;

CREATE TABLE rack_events (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games (id),
    player_id INTEGER NOT NULL REFERENCES players (id),
    action TEXT NOT NULL CHECK (action IN ('shot', 'choice', 'stalemate')),
    detail TEXT NOT NULL,
    undone INTEGER NOT NULL DEFAULT 0 CHECK (undone IN (0, 1))
);
CREATE INDEX rack_events_game ON rack_events (game_id, id);
