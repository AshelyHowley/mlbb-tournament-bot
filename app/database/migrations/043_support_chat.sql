-- Чат поддержки капитанов: капитан получает приглашение один раз за турнир.
ALTER TABLE teams ADD COLUMN support_invited INTEGER NOT NULL DEFAULT 0;
