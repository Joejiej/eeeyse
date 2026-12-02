-- eeeyse 0012：工作任务自动构建（《工作任务自动构建-设计》）。通用数据层、模块定义、需求单、批次、构建步骤、运行记录。
CREATE TABLE module_def (
  id           TEXT PRIMARY KEY,            -- <workspace>-m<version>
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  version      INTEGER NOT NULL,
  kind         TEXT NOT NULL,               -- ranked / stream
  spec         TEXT NOT NULL,               -- 模块定义（JSON）
  status       TEXT NOT NULL,               -- valid / active / retired
  created_at   TEXT NOT NULL,
  meta         TEXT
);
CREATE INDEX ix_module_def_ws ON module_def(workspace_id, version);

CREATE TABLE data_request (
  id           TEXT PRIMARY KEY,            -- req-xxxxxxxx
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  module_id    TEXT NOT NULL REFERENCES module_def(id),
  spec         TEXT NOT NULL,               -- 需求单（JSON，不含令牌）
  token_hash   TEXT NOT NULL,               -- 需求单令牌的 sha256；明文只写在发件箱文件里
  status       TEXT NOT NULL,               -- issued / accepted / unable / delivering / cancelled
  note         TEXT,
  issued_at    TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);

CREATE TABLE batch (
  id          TEXT PRIMARY KEY,             -- 交付方给的 batch_id（全局唯一，幂等）
  request_id  TEXT NOT NULL REFERENCES data_request(id),
  module_id   TEXT NOT NULL,
  period      TEXT NOT NULL,                -- 数据所属的期（YYYY-MM-DD）
  received_at TEXT NOT NULL,
  via         TEXT NOT NULL,                -- push / file
  status      TEXT NOT NULL,                -- accepted / rejected
  items       INTEGER NOT NULL DEFAULT 0,
  errors      TEXT,                         -- 拒收原因 / 警告（JSON）
  digest      TEXT
);
CREATE INDEX ix_batch_module ON batch(module_id, period);

CREATE TABLE item (
  id         INTEGER PRIMARY KEY,
  module_id  TEXT NOT NULL,
  key        TEXT NOT NULL,
  title      TEXT NOT NULL,
  url        TEXT,
  summary    TEXT,
  time       TEXT,
  category   TEXT,
  relevance  REAL,
  fields     TEXT NOT NULL,                 -- 其余字段（JSON）
  first_seen TEXT NOT NULL,
  last_seen  TEXT NOT NULL,
  UNIQUE (module_id, key)
);

CREATE TABLE item_metric (
  item_id INTEGER NOT NULL REFERENCES item(id),
  period  TEXT NOT NULL,
  metric  TEXT NOT NULL,
  value   REAL NOT NULL,
  PRIMARY KEY (item_id, period, metric)
);

CREATE TABLE item_attachment (
  item_id    INTEGER NOT NULL REFERENCES item(id),
  name       TEXT NOT NULL,
  content    TEXT NOT NULL,
  sha        TEXT NOT NULL,
  truncated  INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (item_id, name)
);

CREATE TABLE item_card (
  item_id    INTEGER NOT NULL REFERENCES item(id),
  lang       TEXT NOT NULL DEFAULT 'zh',
  card       TEXT NOT NULL,                 -- 速读卡（JSON）
  status     TEXT NOT NULL,                 -- draft / approved / withdrawn
  source_sha TEXT,                          -- 依据的附件哈希
  review     TEXT,                          -- 审校意见（JSON）
  written_at TEXT NOT NULL,
  PRIMARY KEY (item_id, lang)
);

CREATE TABLE build_step (
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  step         TEXT NOT NULL,               -- team / module / request / data / trial / live
  status       TEXT NOT NULL,               -- pending / running / waiting / done / failed / blocked
  detail       TEXT,
  attempts     INTEGER NOT NULL DEFAULT 0,
  updated_at   TEXT NOT NULL,
  PRIMARY KEY (workspace_id, step)
);

CREATE TABLE run (
  id           INTEGER PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  period       TEXT NOT NULL,
  kind         TEXT NOT NULL,               -- trial / daily
  status       TEXT NOT NULL,               -- running / done / failed
  steps        TEXT,                        -- 各步状态与产出（JSON）
  checks       TEXT,                        -- 自动检查结果（JSON）
  started_at   TEXT NOT NULL,
  finished_at  TEXT
);
CREATE INDEX ix_run_ws ON run(workspace_id, period, id);
