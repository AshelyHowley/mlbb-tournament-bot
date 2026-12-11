-- Голосование за MVP: матча (пост в группе, 10 минут) и турнира (после завершения, 24 часа).
CREATE TABLE IF NOT EXISTS mvp_polls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,              -- 'match' | 'tournament'
    ref         INTEGER NOT NULL,           -- id матча / турнира
    title       TEXT NOT NULL,
    chat_id     TEXT,
    message_id  INTEGER,
    ends_at     TEXT NOT NULL,
    closed      INTEGER NOT NULL DEFAULT 0,
    winner_id   INTEGER,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (kind, ref)
);
CREATE TABLE IF NOT EXISTS mvp_candidates (
    poll_id  INTEGER NOT NULL REFERENCES mvp_polls(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL,
    label    TEXT NOT NULL,
    team     TEXT,
    PRIMARY KEY (poll_id, user_id)
);
CREATE TABLE IF NOT EXISTS mvp_votes (
    poll_id      INTEGER NOT NULL REFERENCES mvp_polls(id) ON DELETE CASCADE,
    voter_id     INTEGER NOT NULL,
    candidate_id INTEGER NOT NULL,
    voted_at     TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (poll_id, voter_id)
);
