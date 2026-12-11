-- Автопост результатов в группу и оповещения участникам о ключевых событиях.
ALTER TABLE matches ADD COLUMN autoposted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN notify_off INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS round_posts (
    tournament_id INTEGER NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
    stage_code    TEXT NOT NULL,
    PRIMARY KEY (tournament_id, stage_code)
);
