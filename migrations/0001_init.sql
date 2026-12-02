-- eeeyse 0001：日报数据层（快照、仓库、每日事实、人工规则）
-- 快照 JSON 是真相来源；本库可随时 `eeeyse db rebuild` 从快照重建。

CREATE TABLE snapshot (
  id            INTEGER PRIMARY KEY,
  module        TEXT NOT NULL DEFAULT 'github-ai',
  day           TEXT NOT NULL,                 -- 2026-11-25
  captured_at   TEXT NOT NULL,                 -- ISO8601 带时区
  universe_size INTEGER NOT NULL,
  source_file   TEXT NOT NULL,
  source_sha    TEXT NOT NULL,
  imported_at   TEXT NOT NULL,
  UNIQUE (module, day)
);

CREATE TABLE repo (
  id          INTEGER PRIMARY KEY,
  full_name   TEXT NOT NULL UNIQUE,            -- owner/repo
  url         TEXT NOT NULL,
  description TEXT,
  language    TEXT,
  license     TEXT,
  homepage    TEXT,
  created_at  TEXT,
  first_seen  TEXT NOT NULL,
  last_seen   TEXT NOT NULL
);

CREATE TABLE repo_topic (
  repo_id INTEGER NOT NULL REFERENCES repo(id),
  topic   TEXT NOT NULL,
  PRIMARY KEY (repo_id, topic)
);

-- 每天每个仓库一行；in_pool=0 表示只出现在「近 N 天新项目」窗口
CREATE TABLE repo_stat (
  snapshot_id   INTEGER NOT NULL REFERENCES snapshot(id),
  repo_id       INTEGER NOT NULL REFERENCES repo(id),
  stars         INTEGER NOT NULL,
  forks         INTEGER,
  pushed_at     TEXT,
  category      TEXT NOT NULL CHECK (category IN ('model','agent','semi')),
  in_pool       INTEGER NOT NULL DEFAULT 1,
  age_days      REAL,
  stars_per_day REAL,
  PRIMARY KEY (snapshot_id, repo_id, in_pool)
);
CREATE INDEX ix_stat_repo ON repo_stat(repo_id, snapshot_id);

-- 人工规则（来自 data/config.json：排除名单与分类覆盖），带理由
CREATE TABLE repo_rule (
  full_name  TEXT PRIMARY KEY,
  exclude    INTEGER NOT NULL DEFAULT 0,
  category   TEXT CHECK (category IS NULL OR category IN ('model','agent','semi')),
  reason     TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);

-- 事件日志：只追加（导入、重建、校验……）；评估与通知读这里
CREATE TABLE event (
  id      INTEGER PRIMARY KEY,
  at      TEXT NOT NULL,
  kind    TEXT NOT NULL,
  subject TEXT,
  payload TEXT                                -- JSON
);
CREATE INDEX ix_event_kind ON event(kind, at);
