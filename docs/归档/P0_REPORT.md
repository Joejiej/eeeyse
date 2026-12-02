# P0 验收报告

> 历史文档，已归档，内容停留在当时，不再更新。现行规范见仓库根目录的 `CONTRIBUTING.md` 与《总体规划》。
>
> 注：P0 在 github-ai-daily 中完成；之后 eeeyse 拆分为独立项目，文中路径以新项目为准。

> 2026-11-25 · 对应 `docs/归档/ARCHITECTURE.md` §7 P0 与 `docs/设计/AGENT_SPEC.md` §4.3 / §4.4 / §6.1

## 1. 底座

| 项 | 结果 |
|---|---|
| 版本管理 | 项目目录已 `git init`；数据、报告、日志、备份、数据库不入库（`.gitignore`）；尚未提交 |
| Python | uv 0.13.10（用户目录安装）+ Python 3.12.16；系统 Python 3.9 未改动 |
| 包结构 | `eeeyse/`：config · db · ingest · boards · cli；`migrations/0001_init.sql`；`config.toml` |
| 数据库 | `data/eeeyse.db`（WAL）：snapshot / repo / repo_topic / repo_stat / repo_rule / event；从 2 份快照重建：670 仓库、1,318 条每日记录、23 条人工规则 |
| 导入 | 幂等；同日不同内容拒收（`--force` 覆盖）；缺字段 / 非法星数拒收；每次导入写事件日志 |
| 对账 | ✅ 数据库算出的 11-25 日榜与现有 `data/board.json` 逐项一致（总榜、增长榜、三类分榜、计数、基线、间隔） |
| 测试 | ✅ 5 / 5：幂等与冲突、坏数据、增量 + 排除 + 分类覆盖、首日模式、对账 |
| 接入每日任务 | `run_daily.sh` 末尾 `eeeyse ingest`（失败不影响报告），已在精简环境下验证 |

命令：`uv run eeeyse db rebuild | stats` · `uv run eeeyse ingest` · `uv run eeeyse board [--day]` · `uv run pytest`

## 2. 验证项

### 2.1 sqlite-vec ✅

Python 3.12.16 / SQLite 3.53.1 可加载 sqlite-vec v0.1.9；向量 KNN 与 FTS5（含 trigram 分词）均可用。系统 Python 3.9 不支持加载扩展，确认必须用新环境。

### 2.2 OpenCode v2.3.0 ✅（真实模型调用待 API Key）

| 规格要求 | 结果 |
|---|---|
| 无界面调用 | 后台服务提供 HTTP API：`session.create`（可指定 agent、model）→ `session.prompt` → `experimental.session.wait` → `session.message.list`；CLI 另有 `opencode run --format json` |
| 鉴权 | 本机服务用 Basic 认证，密码在 `~/.local/state/opencode/service.json`；适配层读取即可，不需要人工配置 |
| 官方 API Key | `credential.create`（integrationID + value）/ `integration.connect.key` |
| 按角色选模型 | Agent 定义含 `model`；会话创建时可覆盖；运行中可 `session.switchModel` |
| 用量 | 每条助手消息带 `tokens`（input / output / reasoning / cache）与 `cost`（美元） |
| 权限 | 每个 agent 一套 `permissions` 规则（action / resource / effect） |
| 结构化输出 | ❌ 没有原生 JSON Schema 参数 → 适配层负责：提示词约束 + 校验 + 失败重试（规格 §5.2 已按此设计） |
| 风险 | 该 HTTP API 自述为 "Experimental"：锁定 2.3.0，升级前跑适配层契约测试 |

### 2.3 Hermes Agent v0.23.4 ✅（真实模型调用待 API Key）

安装：官方脚本（下载后审阅再执行，`--non-interactive`），装在 `~/.hermes`，命令在 `~/.local/bin/hermes`，安装脚本在 `~/.zprofile` 加了一行 PATH。

| 接入条件（规格 §4.4） | 结果 |
|---|---|
| 无界面调用 | ✅ `hermes -z "<prompt>"` 一次性模式只输出最终回答；另有 `hermes serve`（无界面后端）与 `hermes acp` |
| 官方 API Key、按角色指定模型 | ✅ `--provider`（anthropic、openrouter、openai 等）+ `-m`；**`hermes profile` 可为每位专家建立独立实例**（各自的配置、记忆、技能） |
| 用量 | ✅ `--usage-file PATH` 输出 JSON：估算费用、token 数、模型、API 调用次数（失败时也写） |
| 关闭跨会话用户建模 | ✅ 内置 `memory.user_profile_enabled` 可设为 false；Honcho 等外部记忆是可选插件，默认未安装 |
| 技能可导出 | ✅ 技能在 profile 的 `skills/` 目录；`hermes profile export` 可打包；外部技能目录以只读方式挂载 |
| 遥测 | 共享指标默认关闭 |

P1 落地时的约束：
- 每位专家一个 profile；`user_profile_enabled: false`；画像只从 eeeyse 读。
- Hermes 自带 44 个技能，其中包括网页监控、价格监控、竞品新闻、绕过受阻页面、电脑操控等。按规格 §3，**专家 profile 只启用 eeeyse 授予的工具集（`-t`）与技能**，网页抓取 / 浏览 / 电脑操控类全部关闭。
- 技能自动生成与后台整理（curator）产出的技能先进候选区，过评测集再晋升（§4.4 护栏）。

### 2.4 嵌入模型 ✅ → 选 Qwen3-Embedding 0.6B

测试：语料为 48 个项目的中英速读（96 篇），查询 50 条（中英混合、不含项目名）。脚本 `spikes/embed_eval.py`。

| 方案 | R@1 | R@5 | MRR | 备注 |
|---|---|---|---|---|
| BM25（FTS5 trigram） | 0.76 | 0.92 | 0.828 | |
| **qwen3-embedding:0.6b** | **0.96** | **1.00** | **0.974** | 1024 维，639 MB，用时 4.5 s |
| qwen3 + BM25 混合 | 0.94 | 0.98 | 0.961 | |
| bge-m3 | 0.96 | 1.00 | 0.974 | 1024 维，1.2 GB，用时 9.4 s |
| bge-m3 + BM25 混合 | 0.90 | 0.98 | 0.938 | |

结论：
- 两个模型效果相同，**Qwen3-Embedding 0.6B 体积小一半、速度快一倍**，选它；bge-m3 留作备选。
- 在这组「描述需求」的查询上，混合召回反而略降；但关键词对精确名称、版本号类查询有用（本组查询刻意不含名称）。记忆服务保留混合，权重按真实专家记忆数据再调。
- 局限：语料小、任务偏简单。P1 用专家真实记忆（项目档案、日评、问答）重测。

## 3. 本机变化

| 安装 / 修改 | 位置 |
|---|---|
| uv（pip 用户安装） | `~/Library/Python/3.9/bin/uv` |
| Python 3.12.16（uv 管理） | `~/.local/share/uv/python/` |
| OpenCode 2.3.0、Ollama 0.40.16（Homebrew） | `/opt/homebrew` |
| Hermes Agent 0.23.4 | `~/.hermes`、`~/.local/bin/hermes`；`~/.zprofile` 加一行 PATH |
| 嵌入模型 | Ollama：qwen3-embedding:0.6b、bge-m3 |
| 测试时启动的 OpenCode 服务、Ollama 服务 | 已停止 |

## 4. 待办

1. **用 API Key 做一次真实调用**：OpenCode 与 Hermes 各跑一次最小任务，确认用量字段与结构化输出重试链路。需要用户在本机设置 Key（不经过对话）。
2. 初始 git 提交（待用户确认）。
3. 进入 P1：领域逻辑迁移（周 / 月、摘要入库）+ Agent 适配层骨架。
