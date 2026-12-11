-- Роль «стример»: только просмотр (расписание с ID лобби, сетка, составы, профили) и уведомления о матчах.
CREATE TABLE IF NOT EXISTS streamers (
    user_id  INTEGER PRIMARY KEY,
    added_by INTEGER,
    added_at TEXT NOT NULL DEFAULT (datetime('now'))
);
ALTER TABLE matches ADD COLUMN streamer_notified INTEGER NOT NULL DEFAULT 0;
