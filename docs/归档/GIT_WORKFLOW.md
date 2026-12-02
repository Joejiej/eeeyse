# Git 版本规范（本地）

> 历史文档，已归档，内容停留在当时，不再更新。现行规范见仓库根目录的 `CONTRIBUTING.md` 与《总体规划》。
>
> 适用于 eeeyse 早期的单人本机开发。GitHub AI 日报（github-ai-daily）是独立仓库，沿用同一套规范。

## 1. 什么入库，什么不入库

| 入库 | 不入库（走 `backup.py` 备份） |
|---|---|
| 代码 `eeeyse/`、`tests/`、`spikes/` | `data/`（数据库） |
| 迁移 `migrations/`、配置 `config.toml`、`pyproject.toml`、`uv.lock` | `site/`、`logs/`、`.backup/` |
| 文档 `docs/`、`README.md`、`CHANGELOG.md` | `.venv/`、缓存、`*.db` |
| 钩子 `.githooks/` | **任何 API Key / 密码**（Key 只在钥匙串） |

## 2. 分支

| 分支 | 用途 |
|---|---|
| `main` | 只放可用的版本；每个版本一个 tag |
| `feat/<主题>` | 新功能，如 `feat/agent-adapter` |
| `fix/<主题>` | 修复，如 `fix/settings-empty-db` |
| `docs/<主题>` | 只改文档 |
| `spike/<主题>` | 验证性试验，可以不合并 |

流程：从 `main` 拉分支 → 开发 → 提交前检查通过 → 合并回 `main`（优先 fast-forward）→ 需要发版时打 tag → 删除已合并的分支。

## 3. 提交信息

格式：`<类型>(<范围>): <中文摘要>`，正文写「做了什么、为什么」。

| 类型 | 含义 |
|---|---|
| `feat` | 新功能 |
| `fix` | 修复 |
| `docs` | 文档 |
| `refactor` | 不改行为的重构 |
| `test` | 测试 |
| `chore` | 依赖、构建、杂项 |
| `data` | 迁移脚本 / 数据结构变化（需在正文说明是否要 `db rebuild`） |

范围示例：`db`、`ingest`、`settings`、`server`、`report`、`period`、`summary`、`agent`、`docs`。

## 4. 版本号

语义化版本 `vMAJOR.MINOR.PATCH`，1.0 之前：
- **MINOR**（v0.x.0）：完成一个实施阶段或一组成型功能（如 P0、P1）；
- **PATCH**（v0.x.y）：修复与小改进。

每个版本在 `CHANGELOG.md` 记录，并同步 `pyproject.toml` 与 `eeeyse/__init__.py` 里的版本号；打带注释的 tag：`git tag -a v0.2.0 -m "..."`。

## 5. 提交前检查（自动）

`.githooks/pre-commit`（已通过 `git config core.hooksPath .githooks` 启用）：
1. 扫描本次暂存的文件，发现疑似 API Key / 私钥就拒绝提交；
2. 拒绝提交 `data/`、`*.db`、`reports/` 下的文件；
3. 运行全部测试（`uv run pytest -q`），失败就拒绝提交。

确有需要跳过时用 `git commit --no-verify`，并在提交信息里说明原因。

## 6. 发版清单

1. 测试全部通过；`uv run eeeyse db rebuild` 能从快照重建；
2. 更新 `CHANGELOG.md` 与版本号；
3. 合并到 `main`，打 tag；
4. 备份 `data/eeeyse.db`（设置表不可从快照重建）。
