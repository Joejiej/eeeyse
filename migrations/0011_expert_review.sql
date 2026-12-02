-- eeeyse 0011：专家日评（规格 §4.2）。每个工作任务每个快照日一份，可重新生成；保留历史用于「与上次评价相比」与校准。
CREATE TABLE expert_review (
  id           INTEGER PRIMARY KEY,
  at           TEXT NOT NULL,
  workspace_id TEXT NOT NULL,
  day          TEXT NOT NULL,          -- 依据的快照日期
  expert_id    TEXT,                   -- 写这份日评的专家
  data         TEXT NOT NULL,          -- {headline, projects, combos, insights, for_you}
  meta         TEXT
);
CREATE INDEX ix_expert_review_ws ON expert_review(workspace_id, day, id);
