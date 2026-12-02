# 信息采集模块

> 当前实现：2026-12-02。维护采集、Evidence 与交付；模块接收契约见[数据接入](模块/02-数据接入.md)。公开版示例需求见[需求-示例任务采集](设计/需求-示例任务采集.md)。

## 1. 边界与分层

采集独立维护，通过可选插件接入应用。核心数据层、功能层不导入采集包。GitHub AI 日报示例的采集已在 eeeyse 内实现，不依赖原型仓库、bash、launchd 或外部脚本。

```text
启动／每日巡检／手动请求
  → 后台作业 + 跨进程运行锁
  → GitHub API → 每日快照 + README 摘录
  → 数据接入校验并导入 → 日榜与周期名单 → 业务展示

已配置的其他来源 → Adapter → Item → Evidence → 交付组装器
  → eeeyse.signals/1 → 数据接入校验
```

| 文件 | 职责 |
|---|---|
| `acquire/github.py` | GitHub 认证请求、限速、AI 候选池和新星快照、README |
| `acquire/categorize.py` | 仓库初始分类；人工覆盖由接入层应用 |
| `acquire/daily.py` | 快照与摘录文件、运行锁、每日状态、幂等、重试与交付 |
| `acquire/credentials.py` | GitHub token 的系统密钥库存取，不向页面返回明文 |
| `acquire/startup.py` | 可选插件：注册路由、后台启动补采、每日巡检 |
| `acquire/api.py` | 来源健康、Evidence 检索、采集状态、token 配置与手动请求 |
| `acquire/catalog.py` | 来源目录与获取能力 |
| `acquire/sources.py` | GitHub releases、RSS/Atom、HTTP、arXiv、HF、OpenReview、Reddit 等适配器 |
| `acquire/collect.py` | 其他已启用源的执行、重试、日志、Evidence 入库 |
| `acquire/evidence.py` | 内容寻址、TTL、证据检索 |
| `acquire/delivery.py` | Evidence → `eeeyse.signals/1`，不写业务表 |

表内代码路径相对 `eeeyse/`。采集路由已从 `server.py` 迁出，由 `install(app)` 显式挂载；直接 `create_app()` 不装采集插件，适合离线检查。

## 2. 示例任务的配置与运行

`config.example.toml` 的 `[sources.github_ai]` 提供路径默认值。个人覆盖写在不入库的 `config.toml`。所有相对路径相对项目根目录：

- `snapshots`：`data/snapshots/YYYY-MM-DD.json`；
- `board`：`data/board.json`；
- `summaries`：`data/`，摘录位于其中 `readmes/`，周期名单为 `period_boards.json`；
- `daily_at`：`09:30`，按 Asia/Shanghai 判断；
- `enabled`：默认 `true`，设为 `false` 关闭自动采集。

设置页「GitHub 数据采集」保存用户自己的 GitHub personal access token。只读取公开仓库，不需要写权限。凭据保存在系统密钥库服务 `eeeyse`、账户 `source:github`；不写配置、数据库、日志或 API 响应。没有 token 时不匿名抓取，状态给出配置提示。删除 token 会阻止下一次请求；已在途的单次请求可能完成。

启动时先使服务可用，再向 `core.jobs` 提交采集作业。后台完成后刷新页面即可。服务持续运行时，作业系统每分钟巡检，达到 `daily_at` 后补采。失败或部分成功最多每 15 分钟自动重试；重新启动或设置页「检查更新」可以立即重试。`EEEYSE_AUTOPILOT=off` 时不提交作业、不联网，供测试与 CI 使用。关闭应用后不会采集；下次打开自动补当天。

手动 CLI（Mac／Windows 相同）：

```bash
uv run eeeyse collect --daily
uv run eeeyse collect --daily --force
uv run eeeyse collect --source gh-releases
```

普通 `collect` 保留对已配置通用来源的采集；示例每日快照需加 `--daily`。旧版 macOS LaunchAgent 已退役，新用户无需安装。已有安装升级时，应卸载旧的采集 LaunchAgent，并将 plist 移出 `Library/LaunchAgents`，避免它继续调用已移除的 `scripts/collect_daily.sh`。

2026-12-02 本机核实并完成旧采集任务卸载：先备份 plist，再从 launchd 注销并移除自动加载位置，确认任务不再注册；备份与操作记录保存在不入 Git 的 `logs/retired-launchagents/`。独立日报原型的定时任务未作调整。

调度范围须区分：服务内后台作业目前只自动运行示例日报快照与 README；GitHub Release、RSS 等通用来源仍通过 `uv run eeeyse collect` 或采集 API 手动触发，尚未接入新的每日自动调度。移除失效 LaunchAgent 不代表通用来源已由后台作业接管。

## 3. 快照与 README 交付

快照保留现有 JSON 字段：`date`、`captured_at`、`universe_size`、`repos`、`fresh`。GitHub Search 获取候选池，过滤 fork、归档和非 AI 项目；新星使用近 N 天创建的仓库。所有搜索成功且候选池非空才写快照；拒绝不完整搜索响应。快照先校验，再原子写入，再交给现有 `ingest` 导入，业务层继续沿用原有榜单口径。

README 名单覆盖日榜总量、增长、分类总量、分类增长，以及基于已导入快照计算的当前和上一期周／月报中的总量、增长、分类增长、新星项目。近期周期名单由采集交付阶段计算，无需等待外部报告脚本。更早历史不主动回补。

摘录存为 `readmes/<owner>__<repo>.md`，复用非空缓存；清洗后截取前 12000 字符，沿用既有约 12 KB 的口径。manifest 仍为记录数组，保留 `repo`、`ok`、`file`、`description`、`topics`、`stars`、`language`；失败记录 `ok=false` 与 `error`。未获取到或清洗为空时不写空文件、不用简介替代。写文件以临时文件完成后替换。

同日成功且产物齐全时跳过重复获取；摘录或榜单缺失时重试。已有当天快照时复用，只补导入与摘录。`--force` 可重新采集当天快照。各进程以专用 SQLite `BEGIN IMMEDIATE` 互斥，持锁期间不锁业务库；进程退出由系统释放，Windows 无需 `fcntl`。

采集状态保存在 `data/acquire/github-daily.json`，业务审计事件为 `acquire.daily`；系统页和设置页均显示结果。限流、token 无效、网络失败使用明确且不含凭据的错误。README 单项失败不中断其他项，最终为 `partial`；快照成功不代表全部摘录成功。

GitHub 请求最多每秒一次，搜索每次额外间隔 7 秒；单次超时 30 秒。401 提示更新 token，403／429 提示检查权限并稍后重试；不绕过 API 限流，不下载整库作为限流规避手段。

## 4. 通用来源与 Evidence

来源清单的业务定义由[领域热点设计](设计/领域热点-设计.md)维护；`catalog.py` 同步编号、名称、层级、类型、主页、适配器与限制。新增来源先确认业务目的，再实现 `Adapter.fetch() -> list[Item]` 并在 `REGISTRY` 注册。权限或条款不允许本地获取的来源标为外部交付。

适配器只理解外部协议；不读取任务、画像或 Agent。源特有字段放 `Item.meta`。Evidence 与任务交付分离，正文在 `data/cache/evidence/`，数据库保存元数据。`id = sha256(source + url + content)[:12]`，同内容幂等，内容变化产生新证据。

源级隔离：单源失败记 `fetch_log` 与 `fail_streak`，其他来源继续。配置支持 `retries`、`retry_backoff`、`max_items`；重试默认两次。`fetch_log.cached=1` 表示此次返回内容但没有新增 Evidence，不表示没有访问来源。

Evidence 不等于任务已接收的数据：`delivery.batch()` 输出 `eeeyse.signals/1`，携带 `evidence_id` 与 `evidence_sha256`；接收方确定性校验后才入库。`eeeyse.batch/1` 条目契约与 `signals/1` 信号契约均以[数据接入文档](模块/02-数据接入.md)为唯一依据。

## 5. 验证与后续

本地与 macOS／Windows CI 执行全部采集测试，不再排除测试文件。离线桩覆盖凭据不泄漏、认证与限流、从空目录生成快照及摘录、同日幂等、缺文件恢复、单项失败、跨进程锁、后台非阻塞与调度。所有测试不联网、不读取真实 token。

```bash
uv run pytest -q
uv run eeeyse doctor --offline
uv run python scripts/smoke.py
uv run python scripts/public_check.py
```

速读、译文、业务页面与初始规则入库仍由主项目后续版本维护。采集目前交付数据与来源事实，不自动替其他模块改写内容。文档与验收记录见[采集维护边界](ACQUISITION_OWNERSHIP.md)。
