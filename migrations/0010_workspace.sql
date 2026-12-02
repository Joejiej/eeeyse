-- eeeyse 0010：工作任务（一个主题 + 数据来源 + 一支团队）与可复用的领域专家（规格 §11）。
CREATE TABLE workspace (
  id          TEXT PRIMARY KEY,
  title       TEXT NOT NULL,
  summary     TEXT NOT NULL DEFAULT '',
  status      TEXT NOT NULL,          -- intake / charter / building / waiting_data / trial / active / paused / archived
  intake      TEXT,                   -- 需求采集答案（JSON）
  charter     TEXT,                   -- 任务说明书（JSON）
  prev_status TEXT,                   -- 归档前的状态（恢复用）
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);

CREATE TABLE expert (
  id         TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  domain     TEXT NOT NULL,
  job        TEXT,                    -- 岗位说明书（JSON）
  harness    TEXT NOT NULL DEFAULT 'hermes',
  memory_ns  TEXT NOT NULL,           -- RAG 记忆库命名空间
  skills     TEXT NOT NULL DEFAULT '[]',
  status     TEXT NOT NULL,           -- pending_hire / active / archived
  created_at TEXT NOT NULL
);

CREATE TABLE workspace_expert (
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  expert_id    TEXT NOT NULL REFERENCES expert(id),
  is_owner     INTEGER NOT NULL DEFAULT 1,
  since        TEXT NOT NULL,
  PRIMARY KEY (workspace_id, expert_id)
);

CREATE TABLE workspace_module (          -- 任务挂接的数据模块
  workspace_id TEXT NOT NULL REFERENCES workspace(id),
  module       TEXT NOT NULL,
  PRIMARY KEY (workspace_id, module)
);

ALTER TABLE chat_thread ADD COLUMN workspace_id TEXT;
UPDATE chat_thread SET workspace_id = 'github-ai';
CREATE INDEX ix_chat_thread_ws ON chat_thread(workspace_id);

-- 1 号工作任务：现有的 GitHub AI / Agent 项目
INSERT INTO workspace(id, title, summary, status, charter, created_at, updated_at) VALUES (
  'github-ai', 'GitHub AI / Agent 项目', '每天跟踪 GitHub 上 AI 模型、Agent 与工具链项目的增长与新动向', 'active',
  json('{"name":"GitHub AI / Agent 项目","summary":"每天跟踪 GitHub 上 AI 模型、Agent 与工具链项目的增长与新动向","goal":"及时发现值得关注的 AI / Agent 开源项目，用于技术选型、学习与写作选题","uses":["技术选型","跟进行业动态","写作 / 分享选题"],"scope_in":["AI 模型与推理","Agent 框架与运行时","MCP 与工具调用","RAG / 检索","编码 Agent"],"scope_out":["与 AI 无关的项目"],"entities":[{"name":"GitHub 仓库","description":"AI 相关的开源仓库：星数、增长、分类、README"}],"data_needs":[{"entity":"GitHub 仓库","fields":["full_name","url","stars","description","topics","created_at","pushed_at","license","readme"],"frequency":"每天","notes":"由独立项目 GitHub AI 日报交付快照（只读）"}],"report":{"cadence":"每天 09:30","depth":"适中","sections":["今日数字","增长最快","按画像推荐","类别信号","专家日评"]},"success":["每天 5 分钟内知道今天最值得看的 3 个项目及原因"],"expert":{"mode":"reuse","expert_id":"ai-agent","title":"AI / Agent 领域专家","domain":"AI 模型、Agent 框架与工具链、RAG、MCP","why":"1 号任务的原始专家","responsibilities":["把关速读卡","专家日评","专业问答"]},"risks":[],"open_questions":[]}'),
  strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'), strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));

INSERT INTO expert(id, name, domain, job, memory_ns, status, created_at) VALUES (
  'ai-agent', 'AI / Agent 领域专家', 'AI 模型、Agent 框架与工具链、RAG、MCP',
  json('{"responsibilities":["把关速读卡","专家日评","专业问答"],"boundary":"AI 模型、Agent 框架、工具链与相关工程实践"}'),
  'ai-agent', 'active', strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));

INSERT INTO workspace_expert VALUES ('github-ai', 'ai-agent', 1, strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'));
INSERT INTO workspace_module VALUES ('github-ai', 'github-ai');
