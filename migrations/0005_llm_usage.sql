-- eeeyse 0005：模型调用记录（用量监控的数据来源）
CREATE TABLE llm_call (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,
  role        TEXT NOT NULL,
  purpose     TEXT NOT NULL,                  -- role_test / ask / task …
  task_id     TEXT,
  runtime     TEXT NOT NULL,                  -- direct（v1 直连服务商接口）/ opencode / hermes / ollama
  provider_id TEXT,
  model       TEXT,
  ok          INTEGER NOT NULL,
  latency_ms  INTEGER,
  tokens_in   INTEGER,
  tokens_out  INTEGER,
  cost_usd    REAL,                           -- 服务商返回费用时记录；否则为空
  attempt     INTEGER NOT NULL DEFAULT 1,     -- 结构化输出重试序号
  is_fallback INTEGER NOT NULL DEFAULT 0,
  error       TEXT
);
CREATE INDEX ix_llm_call_at ON llm_call(at);
CREATE INDEX ix_llm_call_role ON llm_call(role, at);
