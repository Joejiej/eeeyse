-- eeeyse 0009：生成式首页。Agent 按当天数据与用户画像编排概览页，每个快照日生成一次，可手动重新生成。
CREATE TABLE home_page (
  id           INTEGER PRIMARY KEY,
  at           TEXT NOT NULL,
  module       TEXT NOT NULL,
  snapshot_day TEXT,                 -- 依据的快照日期；与最新快照不同即视为过期
  role         TEXT NOT NULL,        -- 生成者（角色 id）
  data         TEXT NOT NULL,        -- {headline, lead, sections:[{title, size, blocks}]}
  meta         TEXT                  -- 模型、延迟、token 等
);
CREATE INDEX ix_home_page_module ON home_page(module, id);
