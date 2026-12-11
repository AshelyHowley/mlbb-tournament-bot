-- Обратный отсчёт: какие напоминания до старта разосланы (1 - за 24 ч, 2 - за 1 ч, 3 - за 15 мин)
-- и живой закреплённый пост в группе (прогресс регистрации и отсчёт до старта).
ALTER TABLE tournaments ADD COLUMN countdown_stage INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tournaments ADD COLUMN live_chat TEXT;
ALTER TABLE tournaments ADD COLUMN live_msg INTEGER;
ALTER TABLE tournaments ADD COLUMN live_text TEXT;
ALTER TABLE tournaments ADD COLUMN live_done INTEGER NOT NULL DEFAULT 0;
