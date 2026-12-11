-- Свободные агенты: соло-игрок, нажавший «Искать команду», виден капитанам; заявки и приглашения на 24 часа.
ALTER TABLE solo_players ADD COLUMN looking INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS agent_requests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id     INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,                       -- 'apply' (игрок просится) | 'invite' (капитан зовёт)
    status      TEXT NOT NULL DEFAULT 'pending',     -- pending | accepted | declined | expired | cancelled
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    decided_at  TEXT
);
CREATE INDEX IF NOT EXISTS agent_requests_user ON agent_requests (user_id, status);
CREATE INDEX IF NOT EXISTS agent_requests_team ON agent_requests (team_id);
