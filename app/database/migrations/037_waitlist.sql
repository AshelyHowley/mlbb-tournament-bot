-- Лист ожидания: команда зарегистрирована сверх лимита и ждёт освободившегося места.
ALTER TABLE teams ADD COLUMN waitlisted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE teams ADD COLUMN waitlisted_at TEXT;  -- место в очереди: кто раньше встал, тот раньше получит место
