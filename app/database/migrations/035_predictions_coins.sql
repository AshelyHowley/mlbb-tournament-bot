-- Прогнозы зрителей (пост в группе перед матчем) и монеты (общий баланс игрока).
CREATE TABLE IF NOT EXISTS prediction_posts (
    match_id    INTEGER PRIMARY KEY REFERENCES matches(id) ON DELETE CASCADE,
    chat_id     TEXT,
    message_id  INTEGER,
    closes_at   TEXT NOT NULL,
    settled     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS predictions (
    match_id    INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL,
    team_id     INTEGER NOT NULL,
    points      INTEGER,                  -- после подсчёта: 0 или очки за угаданный исход
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (match_id, user_id)
);
-- Монеты: журнал движений, баланс = сумма. reason: 'prediction', 'daily', 'shop', 'refund', 'raffle', 'admin'.
CREATE TABLE IF NOT EXISTS coin_ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    amount      INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    ref         TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS coin_ledger_user ON coin_ledger (user_id);
CREATE UNIQUE INDEX IF NOT EXISTS coin_ledger_once ON coin_ledger (user_id, reason, ref) WHERE ref IS NOT NULL;
