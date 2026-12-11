-- Отложенная рассылка: черновик с временем отправки (UTC); фоновый шаг запускает его, когда время пришло.
ALTER TABLE broadcasts ADD COLUMN scheduled_at TEXT;
