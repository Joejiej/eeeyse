# eeeyse

> 在本机运行的多 Agent 信息助手：一支由「主管」带队的 AI 团队，围绕你关心的主题，每天整理数据、写日报、回答问题。[English](README.en.md)

## 功能

- **工作任务**：每个任务是一支围绕一个主题的团队。新建时主管先问你几个问题，写出任务说明书，确认后自动搭建。
- **日报、周报、月报**：按任务的数据生成，配有项目速读和领域专家的点评。
- **群聊**：在任务页点「问团队」，和主管、领域专家对话；编辑、审校等角色在后台工作。
- **研讨室**：围绕一个专项和领域专家深入讨论、做试验、出报告。内容默认隔离，点「采纳」才进入任务。
- **领域热点**：每天汇总领域内的热点话题，标明来源。
- **示例任务「GitHub AI 日报」**：首次启动即有，跟踪 GitHub 上 AI 相关项目的增长。

所有数据都存在本机。模型调用使用你自己的 API key。

## 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | macOS 或 Windows 10/11 |
| Git | 任意较新版本 |
| uv | Python 包管理工具，会自动安装合适的 Python（3.12 或更高） |
| 模型 | 至少一个模型服务商的 API key，例如 Anthropic、OpenAI、DeepSeek、Moonshot、阿里云百炼、智谱；也可以用本机的 Ollama |

## 安装

1. 安装 uv。

   macOS：

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   Windows（PowerShell）：

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

   安装后重新打开终端，运行 `uv --version` 确认可用。

2. 克隆并安装依赖：

   ```bash
   git clone https://github.com/Joejiej/eeeyse.git
   cd eeeyse
   uv sync
   ```

## 首次启动

1. 自检。命令会创建数据目录和数据库，并逐项说明哪些已就绪、哪些还要配置：

   ```bash
   uv run eeeyse doctor
   ```

   只有标 `✗` 的错误必须处理；标 `!` 的提示表示某项功能暂不可用，不影响启动。

2. 启动服务：

   ```bash
   uv run eeeyse serve
   ```

3. 用浏览器打开 <http://127.0.0.1:8770/>。按 `Ctrl+C` 停止服务。

服务只监听本机地址 `127.0.0.1`，局域网内的其他电脑访问不到。

## 配置模型

第一次打开时，页面顶部会提示配置模型。打开「设置」页（<http://127.0.0.1:8770/settings>）：

1. 在「服务商」里选一个服务商，填入 API key，点「测试」确认能连通。
2. 在「角色模型」里给各角色选服务商和模型。至少要给「主管」和「领域专家」选，群聊才能对话。
3. 在「试一试」里发一句话，确认角色能正常回答。

API key 存在系统密钥库里（macOS 钥匙串、Windows 凭据管理器），不写入文件和数据库，页面上只显示末 4 位。

## 示例任务与数据

「GitHub AI 日报」在首次启动时自动出现在工作台。

在设置页的「GitHub 数据采集」填写自己的 GitHub personal access token（只需读取公开仓库）。token 存在系统密钥库；未配置、无网络或限流时，系统页会显示原因。

启动后会在后台补齐当天快照与 README 摘录，页面可立即使用，采集完成后刷新。服务保持运行时每天 09:30（Asia/Shanghai）自动更新；同日成功后不重复抓取。初次采集需要约数分钟，取决于网络和 GitHub 限流。数据保存在项目的 `data/` 下，无需安装其他项目。

当前已接入快照与 README。完整速读、历史规则与初始内容随示例任务迁移继续完善；领域热点仍通过约定格式接收来源信号。配置和排障见[数据与维护](docs/用户指南/05-数据与维护.md)。

## 更新

```bash
git pull
uv sync
```

然后重启服务。数据库结构的变化会在启动时自动迁移，已有数据保留。

## 数据与隐私

| 内容 | 位置 |
|---|---|
| 数据库（任务、群聊、画像、用量记录） | `data/eeeyse.db` |
| 研讨室的文件与试验产出 | `data/rooms/` |
| API key | 系统密钥库，服务名 `eeeyse` |
| 个人配置（可选） | `config.toml`，从 `config.example.toml` 复制 |

`data/` 和 `config.toml` 都不会被 git 跟踪。调用模型时，相关的任务数据、对话内容和画像会发给你所配置的模型服务商；采集公开仓库时会向 GitHub 官方 API 发送认证读取请求。

## 常见问题

| 现象 | 处理 |
|---|---|
| 提示端口 8770 已被占用 | eeeyse 可能已经在运行，直接打开页面即可；或用 `uv run eeeyse serve --port 8771` 换一个端口 |
| 群聊没有回复，提示没有可用的模型 | 在设置页给「主管」「领域专家」选模型，并确认服务商已启用、已填 key |
| 测试服务商时报错 | 核对 key 和 Base URL；OpenAI 兼容服务的 Base URL 通常以 `/v1` 结尾 |
| Windows 上研讨室提示 B 档试验不可用 | B 档试验依赖 macOS 自带的沙箱，Windows 上自动关闭；A 档分析照常可用 |
| 不确定哪里出了问题 | 运行 `uv run eeeyse doctor`，按提示处理 |

## 文档

- [用户指南](docs/用户指南/README.md)：各功能的使用方法。
- [总体规划](docs/总体规划.md)：架构、模块与版本路线；决策记录见 [`docs/adr/`](docs/adr/)。
- [参与开发](CONTRIBUTING.md)：开发环境、提交规范与检查。
- [更新记录](CHANGELOG.md)。

## 许可证

[MIT](LICENSE)
