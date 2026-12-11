-- Журнал действий персонала (заместители, доп. админы, стримеры): каждая нажатая кнопка и сообщение боту.
-- Смотрит только главный админ.
CREATE TABLE IF NOT EXISTS staff_actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    kind       TEXT NOT NULL,       -- 'button' | 'message'
    data       TEXT,                -- callback_data или текст / тип сообщения
    label      TEXT,                -- надпись на нажатой кнопке
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS staff_actions_user ON staff_actions (user_id, id);
