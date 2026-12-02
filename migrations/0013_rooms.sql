-- eeeyse 0013：研讨室（《研讨室-设计》）。用户与主责专家围绕一个专项讨论、试验、出报告；隔离环境，采纳后才流出。
CREATE TABLE room (
  id           TEXT PRIMARY KEY,           -- r-xxxxxx
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  title        TEXT NOT NULL,
  question     TEXT NOT NULL DEFAULT '',
  success      TEXT NOT NULL DEFAULT '',
  snapshot_day TEXT,                       -- 开室时任务数据的日期；研讨中的分析都基于这一天
  status       TEXT NOT NULL,              -- open / archived
  created_at   TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);
CREATE INDEX ix_room_ws ON room(workspace_id, updated_at);

CREATE TABLE room_material (
  id         INTEGER PRIMARY KEY,
  room_id    TEXT NOT NULL REFERENCES room(id),
  kind       TEXT NOT NULL,                -- item / upload / note
  ref        TEXT,                         -- 条目主键（仓库名 / 条目 key）或文件名
  title      TEXT NOT NULL,
  content    TEXT NOT NULL DEFAULT '',     -- 冻结的内容（条目：速读卡与字段 JSON；上传 / 笔记：文本）
  meta       TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX ix_room_material ON room_material(room_id, id);

CREATE TABLE room_message (
  id      INTEGER PRIMARY KEY,
  room_id TEXT NOT NULL REFERENCES room(id),
  at      TEXT NOT NULL,
  sender  TEXT NOT NULL,                   -- user / expert / system
  text    TEXT NOT NULL DEFAULT '',
  blocks  TEXT,
  meta    TEXT
);
CREATE INDEX ix_room_message ON room_message(room_id, id);

CREATE TABLE experiment (
  id          INTEGER PRIMARY KEY,
  room_id     TEXT NOT NULL REFERENCES room(id),
  tier        TEXT NOT NULL,               -- A / B
  title       TEXT NOT NULL,
  plan        TEXT NOT NULL,               -- 方案（JSON）
  code        TEXT,                        -- B 档脚本
  status      TEXT NOT NULL,               -- proposed / approved / rejected / running / done / failed
  result      TEXT,                        -- 结果（JSON：组件、摘要、产出）
  message_id  INTEGER,                     -- 提出它的那条专家消息
  created_at  TEXT NOT NULL,
  decided_at  TEXT,
  finished_at TEXT
);
CREATE INDEX ix_experiment_room ON experiment(room_id, id);

CREATE TABLE room_report (
  id         INTEGER PRIMARY KEY,
  room_id    TEXT NOT NULL REFERENCES room(id),
  version    INTEGER NOT NULL,
  content    TEXT NOT NULL,                -- 报告（JSON）
  review     TEXT,                         -- 审校意见（JSON）
  status     TEXT NOT NULL,                -- draft / reviewed / final
  meta       TEXT,
  created_at TEXT NOT NULL,
  final_at   TEXT
);
CREATE INDEX ix_room_report ON room_report(room_id, version);

CREATE TABLE room_adoption (
  id         INTEGER PRIMARY KEY,
  room_id    TEXT NOT NULL REFERENCES room(id),
  kind       TEXT NOT NULL,                -- memory / watchlist / profile / publish
  payload    TEXT NOT NULL,                -- 内容与出处（JSON）
  status     TEXT NOT NULL,                -- candidate（记忆候选，第 3 阶段写入）/ applied / pending
  created_at TEXT NOT NULL
);
CREATE INDEX ix_room_adoption ON room_adoption(room_id, id);
