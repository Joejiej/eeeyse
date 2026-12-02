<div align="center">

<img src="docs/images/logo.svg" width="72" alt="eeeyse logo">

# eeeyse

**一支在你电脑上运行的 AI 信息团队**

主管带队、领域专家把关，每天替你盯住一个领域：整理数据、写日报、回答追问、开研讨室深挖。

[![CI](https://github.com/Joejiej/eeeyse/actions/workflows/ci.yml/badge.svg)](https://github.com/Joejiej/eeeyse/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Joejiej/eeeyse?color=4f46e5)](https://github.com/Joejiej/eeeyse/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey)

简体中文 · [English](README.en.md)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
  <img alt="eeeyse 任务页：左侧是 GitHub AI 日报，右侧是团队群聊里领域专家给出的研讨室提议" src="docs/images/hero-light.webp">
</picture>

## 为什么做 eeeyse

信息太多，真正值得看的很少。通用聊天助手要你每次重新交代背景，订阅和榜单又只给数据不给判断。

eeeyse 把一个关注领域交给一支固定的 AI 团队：

- **有分工**：主管理解你的需求并派活；数据管理、分析、编辑、审校在后台各司其职；领域专家负责专业判断。你只和主管、专家两个角色说话。
- **有依据**：速读里的数字必须出自原文，审校逐条核对；专家的判断要标出依据，超出材料的部分会标明是「领域知识」。
- **记得你**：画像记录你的关注点和偏好，日报的编排、专家的回答都按它调整；画像的每次修改都要你确认。
- **在本机**：数据存在你自己的电脑上，模型用你自己的 API key，服务只监听 `127.0.0.1`。

## 快速开始

需要 macOS 或 Windows、[Git](https://git-scm.com/downloads)、[uv](https://docs.astral.sh/uv/)，以及至少一个模型服务商的 API key。

```bash
git clone https://github.com/Joejiej/eeeyse.git
cd eeeyse
uv sync                 # 安装依赖，uv 会自动准备 Python 3.12+
uv run eeeyse doctor    # 自检：哪些已就绪、哪些还要配置
uv run eeeyse serve     # 启动
```

打开 <http://127.0.0.1:8770/>，按页面顶部的提示进入设置页，填入 API key，给「主管」和「领域专家」选好模型，就可以开始了。

<details>
<summary>还没有安装 uv？</summary>

macOS：

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows（PowerShell）：

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

装好后重新打开终端，运行 `uv --version` 确认。其他安装方式见 [uv 文档](https://docs.astral.sh/uv/getting-started/installation/)。

</details>

`doctor` 里标 `✗` 的是必须处理的错误，标 `!` 的只是提示某项功能暂不可用，不影响启动。

## 功能

### 工作任务：一个主题，一支团队

在工作台新建任务，主管先问你几个问题，写出任务说明书；确认后自动组建团队、定义数据、发出需求单，数据到位后试跑，通过检查就每天运行。

<img alt="工作台：任务卡片显示状态、团队成员和今日要点" src="docs/images/workbench.webp">

### 日报、周报、月报

每天从数据里挑出值得看的内容：增长榜、分类榜、新项目，每个项目配一张速读卡（定位、亮点、适合谁、门槛），领域专家写当日点评。周报、月报按周期汇总。

<img alt="日报：今日涨得最快的项目、增长 TOP 10 卡片与速读" src="docs/images/daily.webp">

### 群聊与研讨室

在任何页面按 `⌘J`（Windows 上 `Ctrl+J`）或点「问团队」打开群聊：主管默认回答，`@领域专家` 请专家回答。

需要深挖时让专家开**研讨室**：固定开室当天的数据，钉入材料、上传文件，专家提出试验方案，你批准后运行，最后由专家起草、审校核对、你来定稿出报告。研讨室默认隔离，结论要你点「采纳」才会写回任务和画像。

### 领域热点

把论文、官方博客、社区讨论等「信号」聚成话题，按独立来源数、来源层级和增速计算热度，有原始出处的排在前面。每个话题配话题卡和专家点评。

### 模型自由搭配

内置 Anthropic、OpenAI、OpenRouter、Google Gemini、DeepSeek、Moonshot、阿里云百炼、智谱和本机 Ollama，也可以添加任何兼容 OpenAI 接口的服务。每个角色单独选模型，可以设备用模型；用量按角色和日期统计。

<img alt="设置页：各模型服务商卡片，填写 API key 并测试连接" src="docs/images/settings.webp">

## 示例任务：GitHub AI 日报

首次启动后，工作台里自带一个示例任务，每天跟踪 GitHub 上 AI 模型、Agent 与工具链项目的增长。

要让它有数据，在设置页「GitHub 数据采集」填入一个 GitHub personal access token（只需读取公开仓库的权限）。之后每次启动都会在后台补齐当天的数据，服务一直开着时每天 09:30（北京时间）自动更新。首次采集需要几分钟，页面可以先用，数据到了刷新即可。

> [!NOTE]
> 示例任务的速读、译文和规则仍在迁入 eeeyse（见[路线图](#路线图) v0.20）。在此之前，新安装的示例任务能看到榜单和增长数据，项目卡片暂时显示 GitHub 原始描述，标为「速读待补」。

## 工作原理

```mermaid
flowchart LR
  subgraph 数据
    A[采集模块<br/>GitHub 快照、README] --> I[数据接入<br/>校验与入库]
    S[热点信号<br/>按需求单交付] --> I
  end
  subgraph 团队
    I --> D[数据管理 · 分析]
    D --> E[编辑 · 审校]
    E --> X[领域专家]
    M[主管] <--> X
  end
  X --> R[日报 · 周报 · 月报 · 热点]
  M <--> U((你))
  X <--> U
  U -. 采纳 .-> P[画像与专家记忆]
  P -.-> M
```

eeeyse 是一个分层的模块化单体：FastAPI 提供本地服务，SQLite 存数据，各功能模块通过公开接口和领域事件协作。架构与决策记录见[总体规划](docs/总体规划.md)和 [`docs/adr/`](docs/adr/)。

## 数据与隐私

| 内容 | 位置 |
|---|---|
| 任务、群聊、画像、用量 | `data/eeeyse.db` |
| 研讨室的材料与试验产出 | `data/rooms/` |
| 示例任务的快照与 README 摘录 | `data/` 下，可在配置里改 |
| 模型 API key、GitHub token | 系统密钥库：macOS 钥匙串 / Windows 凭据管理器，服务名 `eeeyse` |
| 个人配置（可选） | `config.toml`，从 `config.example.toml` 复制 |

`data/` 和 `config.toml` 不受 git 跟踪。调用模型时，相关的任务数据、对话和画像会发给你配置的模型服务商；采集示例数据时，会用你的 token 读取 GitHub 公开仓库。除此之外，eeeyse 不向任何地方发送数据。

## 更新

```bash
git pull
uv sync
```

重启服务即可。数据库结构的变化会在启动时自动迁移，已有数据保留。

## 常见问题

<details>
<summary>启动时提示端口 8770 已被占用</summary>

eeeyse 可能已经在运行，直接打开页面即可。也可以换个端口：`uv run eeeyse serve --port 8771`。
</details>

<details>
<summary>群聊没有回复，提示没有可用的模型</summary>

在设置页给「主管」和「领域专家」选好模型，并确认对应的服务商已开启、已填 key。可以用设置页底部的「试一试」直接测试某个角色。
</details>

<details>
<summary>测试服务商连接失败</summary>

核对 key 和 Base URL。兼容 OpenAI 接口的服务，Base URL 通常以 `/v1` 结尾；漏写时测试会自动补上再试一次。测试只请求模型列表，不消耗 token。
</details>

<details>
<summary>Windows 上研讨室提示 B 档试验不可用</summary>

B 档试验在沙箱里运行专家写的 Python 代码，依赖 macOS 自带的 `sandbox-exec`，在 Windows 上自动关闭。A 档分析在两个平台都可用。
</details>

<details>
<summary>示例任务一直没有数据</summary>

确认设置页已填 GitHub token，然后看「系统」页的采集状态，或运行 `uv run eeeyse doctor`。限流或网络失败时会显示原因，可以点「检查更新」重试。
</details>

更多见[用户指南](docs/用户指南/README.md)。

## 路线图

| 版本 | 内容 |
|---|---|
| v0.20 | 示例任务的速读、译文、规则全部内置，开箱即有完整日报 |
| v0.21–v0.23 | 数据库换用 SQLAlchemy + Alembic，后台作业改用 Huey，统一数据源适配器 |
| v0.24 | 研讨室采纳的结论写入专家记忆，回答时带出处引用 |
| v0.25 | 端到端测试与真实模型评测集 |
| v0.26–v0.30 | 前端迁移到 React |
| v1.0 | 接口冻结，正式版 |

完整规划见[总体规划](docs/总体规划.md)。

## 参与贡献

欢迎提 Issue 和 Pull Request。开发环境、代码结构和提交规范见 [CONTRIBUTING.md](CONTRIBUTING.md)；安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

## 致谢

eeeyse 基于 [FastAPI](https://fastapi.tiangolo.com/)、[Pydantic](https://docs.pydantic.dev/)、[uv](https://docs.astral.sh/uv/)、[sqlite-vec](https://github.com/asg017/sqlite-vec) 和 [keyring](https://github.com/jaraco/keyring) 构建。

## 许可证

[MIT](LICENSE)
