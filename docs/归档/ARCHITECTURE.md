# GitHub AI Signal：落地架构规划

> 版本 v1 · 2026-11-25 · 适用于 eeeyse（最初为 github-ai-daily 撰写；2026-11-25 eeeyse 拆为独立项目，日报项目作为第一个模块的数据来源）
> 目标：把现在「几份脚本 + JSON 文件 + 静态页面」的日报，整理成一个分层清晰、可测试、可迁移、出问题能定位的完整项目。

---

## 0. 定位与边界

| 项 | 结论 |
|---|---|
| 用户 | 单人使用（你自己），本机优先，可选部署到一台小服务器或私有静态托管 |
| 核心价值 | 每天 30 秒看懂 GitHub AI 方向的格局与风向；可回看任意一天 / 周 / 月；点开任何项目能看到速读、历史和 README |
| 非目标 | 多租户、公开站点、实时数据、社交功能 |
| **数据来源边界** | 采集（`collect.py`、`fetch_readmes.py`）是**外部输入**，由你维护，本规划不改动、不扩展它的抓取逻辑。新系统只约定一个**导入接口**：采集产出的快照 JSON / README 摘录放到约定目录，后续一切从这里开始 |
| GitHub 页面内嵌 | github.com 禁止 iframe 嵌入，不做代理绕过；详情页展示本地 README 摘录 + 「在 GitHub 打开」 |

---

## 1. 总体架构

```
                ┌──────────────────────────── 外部输入（你维护）────────────────────────────┐
                │  collect.py → data/inbox/snapshots/YYYY-MM-DD.json                         │
                │  fetch_readmes.py → data/inbox/readmes/<owner>__<repo>.md                  │
                └───────────────────────────────┬────────────────────────────────────────────┘
                                                │ 导入接口（只读文件，幂等）
┌───────────────────────────────────────────────▼──────────────────────────────────────────────┐
│ ① 数据层   SQLite（WAL）  aidaily.db           + 原始快照 JSON 归档（不可变，真相来源）           │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│ ② 领域层   aidaily 包：ingest · metrics · boards · periods · summaries · validate · render      │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│ ③ 服务 / 中间件                                                                                │
│    调度：launchd → `aidaily run daily`（步骤编排、锁、运行记录、失败重试）                         │
│    API：FastAPI（只读查询 + 本机写摘要），ETag 缓存                                               │
│    任务队列：summary_jobs 表（会话内手写 / 可选 Claude API worker 共用一套校验闸门）               │
│    运维：结构化日志、健康检查、备份与恢复                                                          │
├───────────────────────────────────────────────────────────────────────────────────────────────┤
│ ④ 前端    静态站点生成（Jinja2 模板 + 原生 JS 组件）为主；同一套组件在 API 模式下按需取数据          │
│    页面：日报 · 周报 · 月报 · 往期 · 项目详情页（新增）· 运维状态页（新增）                         │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

**原则**

1. **快照 JSON 是唯一真相来源**，数据库是可以随时从快照重建的「索引 + 衍生数据」。坏了就删库重放，不怕。
2. **静态优先**：每天产出的 HTML 双击即可看、可离线、可丢到任何静态托管；API 是增强，不是前提。
3. **每一步幂等**：同一天重跑任何步骤结果不变，便于补跑和排错。
4. **人工成果单独保护**：摘要、分类修正、排除名单是不可再生的，写入有版本、有备份。

---

## 2. 数据层

### 2.1 选型

| 方案 | 结论 | 理由 |
|---|---|---|
| **SQLite 3.54（WAL 模式）** | ✅ 采用 | 单文件、零运维、Python 自带；一年约 23 万行星数记录，SQLite 毫无压力；`.backup` 可在线热备 |
| PostgreSQL | 预留 | 只有多用户 / 远程写入时才需要；表结构按可迁移方式设计（不用 SQLite 专有类型） |
| 继续纯 JSON | ❌ | 跨天查询（单项目历史、名次曲线）要读全部文件，一年后会慢；无法约束数据一致性 |

### 2.2 表结构

```sql
-- 每次导入的快照（一天一条）
CREATE TABLE snapshot (
  id            INTEGER PRIMARY KEY,
  day           TEXT NOT NULL UNIQUE,          -- 2026-11-25
  captured_at   TEXT NOT NULL,                 -- ISO8601 带时区
  universe_size INTEGER NOT NULL,
  source_file   TEXT NOT NULL,                 -- 归档 JSON 路径
  source_sha    TEXT NOT NULL,                 -- 防止同一天被不同内容覆盖
  imported_at   TEXT NOT NULL
);

-- 仓库主数据（慢变维度：描述 / 语言 / 许可证取最近一次）
CREATE TABLE repo (
  id          INTEGER PRIMARY KEY,
  full_name   TEXT NOT NULL UNIQUE,            -- owner/repo
  url         TEXT NOT NULL,
  description TEXT,
  language    TEXT,
  license     TEXT,
  homepage    TEXT,
  created_at  TEXT,
  first_seen  TEXT NOT NULL,                   -- 第一次出现在快照的日期
  last_seen   TEXT NOT NULL
);
CREATE TABLE repo_topic (repo_id INTEGER REFERENCES repo(id), topic TEXT, PRIMARY KEY (repo_id, topic));

-- 事实表：每天每个仓库一行
CREATE TABLE repo_stat (
  snapshot_id INTEGER NOT NULL REFERENCES snapshot(id),
  repo_id     INTEGER NOT NULL REFERENCES repo(id),
  stars       INTEGER NOT NULL,
  forks       INTEGER,
  pushed_at   TEXT,
  category    TEXT NOT NULL CHECK (category IN ('model','agent','semi')),
  in_pool     INTEGER NOT NULL DEFAULT 1,      -- 1=候选池  0=仅出现在新项目窗口
  PRIMARY KEY (snapshot_id, repo_id)
);
CREATE INDEX ix_stat_repo ON repo_stat(repo_id, snapshot_id);

-- 人工规则（替代 config.json，带理由与时间）
CREATE TABLE repo_rule (
  repo_id    INTEGER PRIMARY KEY REFERENCES repo(id),
  exclude    INTEGER NOT NULL DEFAULT 0,
  category   TEXT,                             -- 分类覆盖，NULL=不覆盖
  reason     TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- README 摘录（每个版本一行，按内容指纹去重）
CREATE TABLE readme (
  id         INTEGER PRIMARY KEY,
  repo_id    INTEGER NOT NULL REFERENCES repo(id),
  sha        TEXT NOT NULL,
  body       TEXT NOT NULL,                    -- 清洗后的 Markdown，≤12 KB
  fetched_at TEXT NOT NULL,
  UNIQUE (repo_id, sha)
);

-- 摘要（带版本；当前版本 = is_current=1）
CREATE TABLE summary (
  id          INTEGER PRIMARY KEY,
  repo_id     INTEGER NOT NULL REFERENCES repo(id),
  lang        TEXT NOT NULL CHECK (lang IN ('zh','en')),
  tagline     TEXT NOT NULL,
  what        TEXT NOT NULL,
  highlights  TEXT NOT NULL,                   -- JSON 数组，3–4 条
  audience    TEXT NOT NULL,
  caution     TEXT NOT NULL,
  readme_id   INTEGER REFERENCES readme(id),   -- 依据的 README 版本
  author      TEXT NOT NULL,                   -- session / api:<model> / manual
  written_at  TEXT NOT NULL,
  is_current  INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX ux_summary_current ON summary(repo_id, lang) WHERE is_current = 1;

-- 摘要校验结果（每次校验留痕）
CREATE TABLE summary_check (
  summary_id INTEGER REFERENCES summary(id),
  checked_at TEXT, rule TEXT, ok INTEGER, detail TEXT
);

-- 摘要任务队列
CREATE TABLE summary_job (
  id INTEGER PRIMARY KEY, repo_id INTEGER, kind TEXT CHECK (kind IN ('new','review')),
  reason TEXT, status TEXT CHECK (status IN ('queued','done','rejected','skipped')),
  created_at TEXT, finished_at TEXT, note TEXT
);

-- 每日流水线运行记录
CREATE TABLE run (
  id INTEGER PRIMARY KEY, started_at TEXT, finished_at TEXT,
  status TEXT CHECK (status IN ('running','ok','partial','failed')), trigger TEXT
);
CREATE TABLE run_step (
  run_id INTEGER REFERENCES run(id), step TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, attempts INTEGER, message TEXT
);

-- 预计算榜单缓存（可随时清空重算）
CREATE TABLE board_cache (
  kind TEXT, label TEXT, computed_at TEXT, input_sha TEXT, payload TEXT,  -- payload = JSON
  PRIMARY KEY (kind, label)
);
```

**常用视图**：`v_daily_delta`（相邻快照做差）、`v_repo_history`（单项目星数 / 名次序列）、`v_shown_repos`（任一榜单出现过的项目，驱动摘要任务）。

### 2.3 迁移、保留、备份

| 项 | 规划 |
|---|---|
| 迁移 | `migrations/0001_init.sql …` 顺序执行，`schema_version` 表记录；只增不改 |
| 初始化 | `aidaily db rebuild`：清空后按日期顺序重放 `archive/snapshots/*.json`，结果必须与现有 board.json / 周月报一致（对账测试） |
| 保留 | 快照与 repo_stat 永久保留（体积小）；board_cache 可清；run 日志保留 180 天 |
| 备份 | 每日：`sqlite3 .backup` 热备 + 快照 JSON 增量复制，写 iCloud（现有 backup.py 扩展），SHA-256 校验 |
| 恢复演练 | 每月一次 `aidaily restore --dry-run`：从备份重建到临时库并对账，结果写入运维页 |

---

## 3. 领域层（`aidaily` Python 包）

```
aidaily/
  config.py        # 读取 config.toml + 环境变量；所有路径、阈值集中在这里
  db.py            # 连接、事务、迁移
  ingest.py        # 快照 JSON / README 摘录 → DB；校验 schema、幂等、拒绝同日不同内容
  metrics.py       # 做差、增幅、日均、名次变化、日榜次数（纯函数，无 IO）
  boards.py        # 日榜：总榜 / 增长榜 / 分类榜
  periods.py       # 周 / 月：基线选择、无数据周期、新星、覆盖日历
  categorize.py    # 分类规则（从 scripts/ 迁入）+ repo_rule 覆盖
  summaries/
    rules.py       # 规范：字段、亮点条数、省略号、数字溯源（现 check_summaries 的规则）
    store.py       # 版本化读写；写入前必须过 rules
    jobs.py        # 生成待补 / 待复核任务
  render/
    templates/     # Jinja2：layout / daily / period / archive / repo / status
    components/    # tile、row、panel、spotlight、mix、calendar 的模板宏
    assets/        # tokens.css、components.css、app.js（构建时内联）
    i18n/zh.toml en.toml
    site.py        # 静态站点生成
  backup.py
  cli.py           # aidaily ingest | build | check | backup | run | serve | db
```

**约定**

- `metrics` / `periods` 是纯函数：输入数据结构、输出数据结构，不读文件、不碰数据库 → 好测。
- 所有「口径」常量（基线容差 2 天、待复核 30 天、Top N=10）在 `config.toml` 一处定义，页面「口径与方法」直接读它，保证说明与实现一致。

---

## 4. 服务 / 中间件层

### 4.1 调度与编排

```
launchd 09:30 ──> aidaily run daily
                    ├─ lock（同时只允许一个运行）
                    ├─ step: wait_inbox   等采集产物就绪（只读检查，超时则标 partial）
                    ├─ step: ingest       快照 + README → DB
                    ├─ step: compute      日榜 / 本周 / 本月 → board_cache
                    ├─ step: jobs         生成摘要任务（待补 / 待复核）
                    ├─ step: render       生成静态站点
                    ├─ step: check        摘要校验，结果入库
                    └─ step: backup       热备 + 校验
```

- 每步写 `run_step`，失败自动重试 2 次（render / backup 类），仍失败则 run=partial，**不阻塞后续能做的步骤**。
- 采集步骤仍由你现有的 `run_daily.sh` 调用，新编排只从 `wait_inbox` 开始；两者用目录约定解耦。

### 4.2 API（FastAPI + uvicorn，只监听 127.0.0.1）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 最近一次运行状态、各步耗时、备份时间 |
| GET | `/api/days` · `/api/days/{day}` | 日报数据（来自 board_cache） |
| GET | `/api/periods/{week\|month}` · `/{label}` | 周 / 月报数据 |
| GET | `/api/repos/{owner}/{repo}` | 主数据 + 全部历史星数 / 名次 + 当前摘要 + 出现过的榜单 |
| GET | `/api/repos/{owner}/{repo}/readme` | 本地 README 摘录（渲染好的安全 HTML） |
| GET | `/api/search?q=` | 名称 / 描述 / 摘要 / topic 全文检索（SQLite FTS5） |
| GET | `/api/summary-jobs` | 待补 / 待复核清单 |
| PUT | `/api/repos/{owner}/{repo}/summary/{lang}` | 写摘要：先过 `rules`，不合规返回 422 与原因；需本机 token |

- 缓存：响应带 `ETag = input_sha`，数据没变就 304。
- 静态文件：同一进程挂载 `site/`，替代现在的 `python -m http.server`。
- 安全：默认只绑 127.0.0.1；写接口需要 `AIDAILY_TOKEN`（存 macOS 钥匙串）；所有 README 渲染沿用现有白名单策略。

### 4.3 摘要生产线

```
summary_job(queued) ──> 生成者 ──> rules 校验 ──通过──> summary(新版本, is_current=1) ──> 重新 render
                         │                 └─不通过──> job=rejected，原因入库，页面继续显示「速读待补」
                         ├─ 会话内手写（现状）
                         └─ 可选：Claude API worker（需 ANTHROPIC_API_KEY，只读本地 README）
```

两种生成者共用同一道校验闸门，保证规范一致。

### 4.4 运维

| 能力 | 做法 |
|---|---|
| 日志 | JSON Lines：`logs/aidaily-YYYY-MM-DD.jsonl`，每条带 run_id / step |
| 健康 | `/api/health` + 前端「运维状态」页：最近 14 次运行、各步状态、备份与恢复演练结果 |
| 告警（可选） | 运行失败时 macOS 通知；默认关闭 |
| 配置 | `config.toml`（口径、路径、端口、备份目录）；密钥只放环境变量 / 钥匙串 |
| 环境 | Python 升级到 3.12（用 uv 管理虚拟环境，锁定依赖：fastapi、uvicorn、jinja2） |

---

## 5. 前端

### 5.1 形态

- **默认：静态站点**（现状的升级版）。构建时把数据注入模板，产物仍是单文件可离线 HTML。
- **增强：API 模式**。通过 `serve` 打开时，详情页和搜索改走 API，可查全部历史；离线打开自动退回静态数据。

### 5.2 设计系统

| 层 | 内容 |
|---|---|
| Tokens | 颜色（米白 / 暗色两套，已有）、字号阶梯、间距 4px 基数、圆角（10/14/18）、阴影、动效时长；一个 `tokens.css` |
| 组件 | Tile（项目卡）· Row（榜单行）· Panel（原位下拉速读 + README）· Spotlight（焦点卡）· MixBar（构成条）· LangBars · Calendar（覆盖日历）· KPI · Pager · Badge（分类 / 名次 / 日榜 / 速读待补）· Sparkline / StarChart |
| 布局 | 12 栏 bento，最大 1560px；断点 1240 / 980 / 760 |
| 文案 | `i18n/zh.toml`、`en.toml` 两份字典，模板里只写 key（取代现在散在 Python 里的 `bi()` 中英字符串） |
| 无障碍 | 键盘可达（Tab / Enter / Esc / `/`）、`aria-expanded`、对比度 AA、`prefers-reduced-motion` |

### 5.3 页面清单

| 页面 | 状态 | 说明 |
|---|---|---|
| 日报 `index.html` / `YYYY-MM-DD.html` | 已有 | 迁到模板 |
| 周报 / 月报 | 已有 | 迁到模板 |
| 往期 `archive.html` | 已有 | 增加按月日历视图 |
| **项目详情 `repo/<owner>__<repo>.html`** | 新增 | 全历史星数曲线、名次曲线、所有上榜记录、中英摘要（含历史版本）、README |
| **运维状态 `status.html`** | 新增 | 运行记录、待补 / 待复核、备份状态 |

### 5.4 前端质量

- 视觉回归：Playwright 对 4 个断点 × 明 / 暗 × 中 / 英截图，与基准图对比。
- HTML 金标准测试：用固定快照生成页面，与提交的基准文件对比。
- 预算：首页 HTML ≤ 400 KB，首屏无外部请求。

---

## 6. 工程规范

| 项 | 规范 |
|---|---|
| 版本管理 | 项目目录 `git init`；`data/archive/` 与 `aidaily.db` 不入库（走备份），`docs/`、代码、迁移、测试入库 |
| 目录 | 见下 |
| 测试 | pytest：metrics / periods 单元测试（含漏跑、跨月、无基线等边界）；ingest 幂等测试；rebuild 对账测试；摘要规则测试 |
| 代码风格 | ruff + 类型标注；pre-commit |
| 文档 | `README.md`（使用）· `docs/ARCHITECTURE.md`（本文）· `docs/METHOD.md`（口径）· `CHANGELOG.md` |

```
github-ai-daily/
  aidaily/                  # 领域 + 服务代码（见 §3）
  migrations/               # 0001_init.sql …
  tests/                    # pytest + fixtures（几份裁剪过的快照）
  docs/
  data/
    inbox/                  # 采集产物落点（你的采集脚本写这里）
    archive/snapshots/      # 导入后归档的快照 JSON（不可变）
    aidaily.db
  site/                     # 生成的静态站点（替代 reports/）
  logs/
  config.toml
  pyproject.toml
  scripts/                  # 旧脚本，迁移完成后只保留采集与 run_daily.sh
```

---

## 7. 实施路线

每个阶段结束时现有页面都能正常使用，不出现「改到一半不能看」。

| 阶段 | 内容 | 验收标准 | 估计 |
|---|---|---|---|
| **P0 基础** | git init；Python 3.12 + uv；`aidaily` 包骨架；config.toml；SQLite 迁移；`ingest` + `db rebuild` | 从现有两份快照重建数据库；生成的日榜与现在的 board.json 逐项一致 | 1–2 天 |
| **P1 领域迁移** | metrics / boards / periods / summaries 迁入包；摘要 JSON → summary 表（保留历史）；规则测试 | 新旧两套生成的日 / 周 / 月数据对账一致；pytest 通过 | 2–3 天 |
| **P2 编排与 API** | `aidaily run daily`（锁、步骤、重试、run 记录）；FastAPI 只读接口 + 写摘要接口；替换 http.server | launchd 跑通一整天；`/api/health` 正确反映步骤状态 | 2 天 |
| **P3 前端模板化** | Jinja2 模板 + 组件宏 + i18n 字典；项目详情页；运维状态页 | 新旧页面视觉回归差异只在新增内容；详情页可看全历史 | 3–4 天 |
| **P4 运维收尾** | 热备 + 恢复演练；结构化日志；视觉回归进 CI；可选部署到私有托管 | 恢复演练通过；一周无人值守运行无失败 | 1–2 天 |

**切换方式**：P0–P2 期间新旧并行，旧脚本继续出报告；P3 验收后把 `reports/` 指向新 `site/`，旧渲染脚本下线。

---

## 8. 风险与待你决定

| 项 | 说明 | 建议 |
|---|---|---|
| 采集稳定性 | 新系统完全依赖采集产物按时出现；采集出问题时只能标 partial | 采集仍由你维护；新系统在运维页清楚显示「今天没收到快照」 |
| 摘要产能 | 会话内手写依赖会话开着 | 想完全无人值守就启用 Claude API worker（需要 API Key） |
| 部署范围 | 只在本机，还是放到服务器 / 私有托管随时随地看 | 先本机；要外网访问时再加登录（如 Cloudflare Access） |
| Python 版本 | 系统自带 3.9，部分新语法 / 依赖不支持 | P0 升到 3.12，用 uv 隔离，不动系统 Python |
