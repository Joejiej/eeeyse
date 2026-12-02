-- eeeyse 0006：服务商的模型预设开关（逗号分隔的预设组名，如 "gpt"；空 = 不用预设）
ALTER TABLE provider ADD COLUMN presets TEXT;
UPDATE provider SET presets = 'gpt' WHERE id = 'openai' OR id LIKE 'custom-%';
