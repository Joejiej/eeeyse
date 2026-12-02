-- eeeyse 0007：用户画像（基础画像 + 任务画像）。只存用户确认过的字段，不存对话原文。
CREATE TABLE profile_field (
  layer      TEXT NOT NULL CHECK (layer IN ('base','task')),
  module     TEXT NOT NULL DEFAULT '',          -- 基础画像为空串；任务画像为模块 id
  field      TEXT NOT NULL,
  value      TEXT NOT NULL,                     -- JSON：字符串或字符串数组
  source     TEXT NOT NULL,                     -- user / proposal:<id> / rollback:<history id>
  updated_at TEXT NOT NULL,
  PRIMARY KEY (layer, module, field)
);

CREATE TABLE profile_history (
  id        INTEGER PRIMARY KEY,
  at        TEXT NOT NULL,
  layer     TEXT NOT NULL,
  module    TEXT NOT NULL,
  field     TEXT NOT NULL,
  old_value TEXT,                               -- NULL = 之前没有
  new_value TEXT,                               -- NULL = 被清除
  source    TEXT NOT NULL
);
CREATE INDEX ix_profile_history_at ON profile_history(at);

-- Agent 提出的小范围修改提议，用户确认后才生效
CREATE TABLE profile_proposal (
  id          INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,
  layer       TEXT NOT NULL CHECK (layer IN ('base','task')),
  module      TEXT NOT NULL DEFAULT '',
  changes     TEXT NOT NULL,                    -- JSON：[{field, value}]，最多 3 项
  reason      TEXT NOT NULL,                    -- 简短理由（不含对话原文）
  proposed_by TEXT NOT NULL,                    -- 角色
  status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
  decided_at  TEXT
);
