-- eeeyse 0002：模型服务商与角色模型分配。
-- API Key 不入库：只存钥匙串里的引用与末 4 位提示。

CREATE TABLE provider (
  id            TEXT PRIMARY KEY,               -- anthropic / openai / … / custom-xxx
  kind          TEXT NOT NULL,                  -- 接口类型：anthropic / openai_compat / gemini / ollama
  label         TEXT NOT NULL,
  base_url      TEXT NOT NULL,
  enabled       INTEGER NOT NULL DEFAULT 1,
  key_hint      TEXT,                           -- 例如 …a1b2；NULL = 未设置
  key_updated   TEXT,
  last_test_at  TEXT,
  last_test_ok  INTEGER,
  last_test_msg TEXT,
  models_json   TEXT,                           -- 测试连接时拉到的模型列表（JSON 数组）
  updated_at    TEXT NOT NULL
);

CREATE TABLE role_model (
  role              TEXT PRIMARY KEY,           -- concierge / steward / analyst / editor / expert / reviewer / operator / architect / embedding
  runtime           TEXT NOT NULL,              -- opencode / hermes / ollama
  provider_id       TEXT REFERENCES provider(id),
  model             TEXT,
  fallback_provider TEXT REFERENCES provider(id),
  fallback_model    TEXT,
  daily_budget_usd  REAL,                       -- 暂只记录
  updated_at        TEXT NOT NULL
);
