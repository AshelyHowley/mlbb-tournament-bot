-- Чек-ин: капитан подтверждает участие перед стартом.
-- teams.checkin_at - когда подтвердили (NULL - ещё нет); checkin_stage - какое сообщение уже отправлено:
-- 0 ничего, 1 приглашение (за 2 ч), 2 напоминание (за 1 ч), 3 предупреждение (дедлайн, +15 мин).
-- tournaments.checkin_opened - админ получил «чек-ин открыт»; checkin_done - неподтвердившие сняты, итог отправлен.
ALTER TABLE teams ADD COLUMN checkin_at TEXT;
ALTER TABLE teams ADD COLUMN checkin_stage INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tournaments ADD COLUMN checkin_opened INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tournaments ADD COLUMN checkin_done INTEGER NOT NULL DEFAULT 0;
