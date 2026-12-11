-- Расписание матчей: напоминание капитанам за 15 минут отправлено (reminded = 1) и ID лобби,
-- который капитан прислал боту для соперника (lobby_id, lobby_from - кто прислал).
ALTER TABLE matches ADD COLUMN reminded INTEGER NOT NULL DEFAULT 0;
ALTER TABLE matches ADD COLUMN lobby_id TEXT;
ALTER TABLE matches ADD COLUMN lobby_from INTEGER;
