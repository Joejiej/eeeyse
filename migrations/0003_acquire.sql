-- eeeyse 0003：信息搜集（源登记、抓取日志、证据索引）。
-- 正文不入库：按内容寻址存在 cache/evidence/<id>.md（见 eeeyse/acquire/evidence.py）。

CREATE TABLE source (
  id           TEXT PRIMARY KEY,          -- gh-releases / hn-llm / blog-xxx
  type         TEXT NOT NULL,             -- github_releases / rss / http
  label        TEXT,
  enabled      INTEGER NOT NULL DEFAULT 1,
  config       TEXT NOT NULL DEFAULT '{}',-- 源自己的参数（JSON）
  last_run     TEXT,
  last_status  TEXT,                      -- ok / partial / failed
  last_error   TEXT,
  fail_streak  INTEGER NOT NULL DEFAULT 0,
  updated_at   TEXT NOT NULL
);

CREATE TABLE fetch_log (
  id      INTEGER PRIMARY KEY,
  at      TEXT NOT NULL,
  source  TEXT,
  url     TEXT,
  status  INTEGER,                        -- HTTP 状态；0 表示本地解析错误
  items   INTEGER NOT NULL DEFAULT 0,
  bytes   INTEGER NOT NULL DEFAULT 0,
  ms      INTEGER NOT NULL DEFAULT 0,
  cached  INTEGER NOT NULL DEFAULT 0,
  error   TEXT
);
CREATE INDEX ix_fetch_at ON fetch_log(at);

CREATE TABLE evidence (
  id           TEXT PRIMARY KEY,          -- sha256(source+url+content)[:12]
  source       TEXT NOT NULL,
  kind         TEXT NOT NULL,             -- release / article / readme / page
  url          TEXT NOT NULL,
  title        TEXT,
  excerpt      TEXT,
  content_ref  TEXT NOT NULL,
  sha256       TEXT NOT NULL,
  fetched_at   TEXT NOT NULL,
  confidence   TEXT NOT NULL,             -- high / medium / low
  ttl_days     INTEGER NOT NULL DEFAULT 30,
  license      TEXT,
  http_status  INTEGER,
  content_type TEXT,
  meta         TEXT                       -- 源特定信息（JSON）
);
CREATE INDEX ix_evidence_source ON evidence(source, fetched_at);
