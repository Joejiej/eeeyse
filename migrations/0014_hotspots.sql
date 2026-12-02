-- eeeyse 0014：领域热点（《领域热点-设计》）。信号 → 话题 → 每日简报；信号由数据获取一侧交付或用户提交，eeeyse 不自己抓取。
CREATE TABLE hot_source (
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  id           TEXT NOT NULL,              -- 来源编号，如 arxiv、hn
  name         TEXT NOT NULL,
  tier         INTEGER NOT NULL,           -- 1 一手出处 / 2 专业媒体 / 3 社区讨论 / 4 榜单评测
  kind         TEXT NOT NULL,              -- paper / official / media / community / leaderboard / repo
  home         TEXT,                       -- 主页（给数据获取一侧的提示）
  note         TEXT,
  enabled      INTEGER NOT NULL DEFAULT 1,
  internal     INTEGER NOT NULL DEFAULT 0, -- 1 = eeeyse 内部生成（如 GitHub 日报），不写进需求单
  PRIMARY KEY (workspace_id, id)
);

CREATE TABLE hot_request (
  id           TEXT PRIMARY KEY,           -- hreq-xxxxxxxx
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  spec         TEXT NOT NULL,              -- 不含令牌
  token_hash   TEXT NOT NULL,
  status       TEXT NOT NULL,              -- issued / delivering / cancelled
  issued_at    TEXT NOT NULL,
  updated_at   TEXT NOT NULL
);

CREATE TABLE hot_batch (
  id           TEXT PRIMARY KEY,           -- 交付方给的 batch_id
  request_id   TEXT NOT NULL REFERENCES hot_request(id),
  workspace_id TEXT NOT NULL,
  period       TEXT NOT NULL,
  received_at  TEXT NOT NULL,
  via          TEXT NOT NULL,              -- push / file
  status       TEXT NOT NULL,              -- accepted / rejected
  signals      INTEGER NOT NULL DEFAULT 0,
  errors       TEXT
);

CREATE TABLE signal (
  id           INTEGER PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  key          TEXT NOT NULL,              -- 去重键：交付与用户提交用链接；内部信号用 gh:<仓库>:<日期>
  url          TEXT,
  title        TEXT NOT NULL,
  source       TEXT NOT NULL,              -- 发布方名称：判断来源是否独立
  channel      TEXT,                       -- 来源清单编号
  tier         INTEGER NOT NULL,
  listed       INTEGER NOT NULL DEFAULT 1, -- 0 = 不在来源清单里
  kind         TEXT,
  published    TEXT,
  summary      TEXT,
  excerpt      TEXT,
  metrics      TEXT,
  period       TEXT NOT NULL,              -- 所属日期
  origin       TEXT NOT NULL,              -- delivery / user / internal
  batch_id     TEXT,
  created_at   TEXT NOT NULL,
  UNIQUE (workspace_id, key)
);
CREATE INDEX ix_signal_day ON signal(workspace_id, period);

CREATE TABLE topic (
  id           INTEGER PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  title        TEXT NOT NULL,
  first_day    TEXT NOT NULL,
  last_day     TEXT NOT NULL,
  relevance    REAL NOT NULL DEFAULT 0.5,
  verify       TEXT NOT NULL DEFAULT 'relayed', -- primary / relayed / disputed / corrected
  created_at   TEXT NOT NULL
);
CREATE INDEX ix_topic_ws ON topic(workspace_id, last_day);

CREATE TABLE topic_signal (
  topic_id  INTEGER NOT NULL REFERENCES topic(id),
  signal_id INTEGER NOT NULL REFERENCES signal(id),
  PRIMARY KEY (topic_id, signal_id)
);
CREATE INDEX ix_topic_signal_sig ON topic_signal(signal_id);

CREATE TABLE topic_day (
  topic_id  INTEGER NOT NULL REFERENCES topic(id),
  day       TEXT NOT NULL,
  heat      REAL NOT NULL,
  rank      INTEGER,
  lifecycle TEXT NOT NULL,                 -- new / rising / steady / cooling / reversed
  verify    TEXT NOT NULL,
  reason    TEXT NOT NULL,
  new_signals INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (topic_id, day)
);

CREATE TABLE hot_brief (
  id           INTEGER PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  day          TEXT NOT NULL,
  content      TEXT NOT NULL,              -- {headline, topics:[{topic_id, card, review, comment, ...}]}
  meta         TEXT,
  created_at   TEXT NOT NULL,
  UNIQUE (workspace_id, day)
);
