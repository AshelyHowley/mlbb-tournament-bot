-- Активность в группах (для допуска к розыгрышам), заказы магазина, розыгрыши по билетам.
CREATE TABLE IF NOT EXISTS group_activity (
    user_id  INTEGER NOT NULL,
    day      TEXT NOT NULL,            -- YYYY-MM-DD по часовому поясу бота
    n        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
CREATE TABLE IF NOT EXISTS shop_orders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    item        TEXT NOT NULL,
    payload     TEXT,
    price       INTEGER NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',   -- pending | done | refunded
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS raffles (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    prize         TEXT NOT NULL,
    ticket_price  INTEGER NOT NULL,
    ends_at       TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'open',    -- open | drawn
    winner_id     INTEGER,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS raffle_tickets (
    raffle_id  INTEGER NOT NULL REFERENCES raffles(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL,
    n          INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (raffle_id, user_id)
);
