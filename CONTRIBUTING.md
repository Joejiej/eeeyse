# 参与开发

> 给想修改 eeeyse 代码或文档的人：开发环境、代码结构、检查、分支与提交规范。使用方法见 [README](README.md)。

## 1. 开发环境

```bash
git clone https://github.com/Joejiej/eeeyse.git
cd eeeyse
uv sync                                   # 同时安装开发依赖：pytest、ruff、pyright、import-linter
git config core.hooksPath .githooks      # 启用提交前检查
```

Windows 上的提交前检查是 bash 脚本，在 Git Bash 里运行 `git commit` 即可。

## 2. 代码结构

eeeyse 是分层的模块化单体，依赖只能从上层指向下层：

| 层 | 目录 | 放什么 |
|---|---|---|
| L0 基础设施 | `eeeyse/core/` | 配置、数据库、请求上下文、页面、领域事件、后台作业 |
| L1 模型层 | `eeeyse/llm/` | 模型调用、角色设置、用量、结构化输出 |
| L2 数据接入 | `eeeyse/data/` | 数据接收协议与数据源 |
| L3 功能 | `eeeyse/features/<功能>/` | 工作任务、日报、群聊、研讨室、热点等；`__init__.py` 是对外的公开接口 |
| 组装 | `eeeyse/app.py` | 注册路由、事件订阅、后台巡检 |
| 入口 | `eeeyse/server.py`、`eeeyse/cli.py` | 本地服务与命令行 |

功能之间只能通过公开接口调用：`from eeeyse.features import <功能>`。`eeeyse/acquire/` 是数据采集模块，由采集侧单独维护。

设计与决策见 [《总体规划》](docs/总体规划.md)、[`docs/adr/`](docs/adr/) 和 [`docs/设计/`](docs/设计/)。

## 3. 检查与测试

提交前检查会依次运行下面几项，也可以手动运行：

```bash
uv run ruff check eeeyse tests          # 代码规范
uv run lint-imports                     # 依赖方向
uv run pyright                          # 类型检查：错误数不得超过 .pyright-baseline
uv run pytest -q                        # 测试，含架构测试与交付契约测试
uv run eeeyse doctor --offline          # 安装自检
uv run python scripts/smoke.py          # 启动冒烟
```

CI 在 macOS 和 Windows 上各跑一遍，配置见 `.github/workflows/ci.yml`。

**测试不调用真实模型、不联网**。需要模型的地方用桩替换；需要密钥库的地方用内存实现。

## 4. 数据库迁移

迁移脚本放在 `migrations/`，按文件名顺序执行，启动时自动应用。**已发布的迁移只增不改**：要改表结构就新增一个迁移文件。

## 5. 分支与提交

| 分支 | 用途 |
|---|---|
| `main` | 只放可用的版本；每个版本一个 tag |
| `feat/<主题>` | 新功能 |
| `fix/<主题>` | 修复 |
| `docs/<主题>` | 只改文档 |

提交信息的格式是 `<类型>(<范围>): <摘要>`，正文写做了什么、为什么。

| 类型 | 含义 |
|---|---|
| `feat` | 新功能 |
| `fix` | 修复 |
| `docs` | 文档 |
| `refactor` | 不改行为的重构 |
| `test` | 测试 |
| `ci` | 持续集成 |
| `chore` | 依赖、构建、杂项 |
| `data` | 数据库迁移或数据结构变化 |

## 6. 版本与发布

版本号遵循语义化版本，1.0 之前：MINOR（`0.x.0`）对应一组成型功能，PATCH（`0.x.y`）对应修复与小改进。

发布时：

1. 检查与测试全部通过，CI 为绿。
2. 在 `CHANGELOG.md` 记录本版本，同步 `pyproject.toml` 与 `eeeyse/__init__.py` 里的版本号。
3. 合并到 `main`，打带注释的 tag，例如 `git tag -a v0.19.0 -m "..."`。

## 7. 不要提交的内容

- API key、token、密码：key 只存系统密钥库。提交前检查会扫描暂存的文件。
- `data/`、`*.db` 和个人的 `config.toml`。
- 本机路径和个人信息。推送前可以运行 `uv run python scripts/public_check.py` 检查。

## 8. 报告问题与安全问题

普通问题和功能建议请提 Issue。安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。
