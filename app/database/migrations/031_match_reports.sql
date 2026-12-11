-- Результаты от капитанов: победитель сдаёт результат со скриншотом, соперник подтверждает или оспаривает.
-- status: pending (ждём соперника 5 минут) | confirmed | auto (молчание - засчитано) | disputed (решает админ)
--         | resolved (админ решил спор) | cancelled (результат записан иначе, например админом в сетке)
CREATE TABLE IF NOT EXISTS match_reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id    INTEGER NOT NULL REFERENCES matches (id) ON DELETE CASCADE,
    reporter_id INTEGER NOT NULL,
    winner_id   INTEGER NOT NULL,
    score_w     INTEGER NOT NULL DEFAULT 1,
    score_l     INTEGER NOT NULL DEFAULT 0,
    photo       TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    decided_at  TEXT,
    decided_by  INTEGER
);
CREATE INDEX IF NOT EXISTS match_reports_match_idx ON match_reports (match_id);
CREATE INDEX IF NOT EXISTS match_reports_status_idx ON match_reports (status);
