CREATE TABLE nine_ball_racks (
    game_id INTEGER PRIMARY KEY REFERENCES games (id),
    edition TEXT NOT NULL
);

CREATE TABLE nine_ball_events (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES nine_ball_racks (game_id),
    made_at REAL NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('shot', 'push_out', 'take', 'hand_back', 'warn', 'undo')),
    detail TEXT NOT NULL
);
CREATE INDEX nine_ball_events_game ON nine_ball_events (game_id);

ALTER TABLE shots ADD COLUMN replay_key TEXT;
