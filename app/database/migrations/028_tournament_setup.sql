-- Анкета турнира: даты регистрации и старта, тип боёв, формат, лимит команд, награды, задания, баны героев.
-- Время хранится в UTC в виде 'YYYY-MM-DD HH:MM:SS', как datetime('now').
-- auto_mode - автоматика открытия/закрытия регистрации; auto_opened / auto_closed - автоматика уже
-- отработала (или админ переключил регистрацию вручную), повторно бот её не трогает.
ALTER TABLE tournaments ADD COLUMN reg_open_at TEXT;
ALTER TABLE tournaments ADD COLUMN reg_close_at TEXT;
ALTER TABLE tournaments ADD COLUMN starts_at TEXT;
ALTER TABLE tournaments ADD COLUMN battle_type TEXT;
ALTER TABLE tournaments ADD COLUMN format TEXT;
ALTER TABLE tournaments ADD COLUMN team_limit INTEGER;
ALTER TABLE tournaments ADD COLUMN rewards TEXT;
ALTER TABLE tournaments ADD COLUMN tasks TEXT;
ALTER TABLE tournaments ADD COLUMN hero_bans TEXT;
ALTER TABLE tournaments ADD COLUMN auto_mode INTEGER NOT NULL DEFAULT 1;
ALTER TABLE tournaments ADD COLUMN auto_opened INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tournaments ADD COLUMN auto_closed INTEGER NOT NULL DEFAULT 0;
