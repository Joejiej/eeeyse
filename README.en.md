# eeeyse

> A local, multi-agent information assistant: an AI team led by a "Concierge" that tracks the topics you care about, organizes data every day, writes daily reports and answers your questions. The interface is in Chinese. [中文](README.md)

## Features

- **Work tasks**: each task is a team built around one topic. The Concierge asks you a few questions, drafts a task charter, and sets everything up once you confirm.
- **Daily, weekly and monthly reports**: generated from the task's data, with project briefs and comments from the domain expert.
- **Group chat**: click 「问团队」 on a task page to talk to the Concierge and the domain expert; editors and reviewers work in the background.
- **Research rooms**: dig into one topic with the domain expert, run experiments and write a report. Rooms are isolated; content flows back to the task only when you adopt it.
- **Domain hot topics**: a daily digest of hot topics in your domain, each with its sources.
- **Example task "GitHub AI Daily"**: created on first start; tracks the growth of AI-related projects on GitHub.

All data stays on your machine. Model calls use your own API keys.

## Requirements

| Item | Requirement |
|---|---|
| OS | macOS, or Windows 10/11 |
| Git | Any recent version |
| uv | Python package manager; installs a suitable Python (3.12+) automatically |
| Models | An API key for at least one provider, e.g. Anthropic, OpenAI, DeepSeek, Moonshot, Alibaba Bailian, Zhipu; or a local Ollama |

## Install

1. Install uv.

   macOS:

   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

   Windows (PowerShell):

   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```

   Open a new terminal and run `uv --version` to confirm.

2. Clone and install dependencies:

   ```bash
   git clone https://github.com/Joejiej/eeeyse.git
   cd eeeyse
   uv sync
   ```

## First start

1. Run the self-check. It creates the data directory and database, and reports what is ready and what still needs configuring:

   ```bash
   uv run eeeyse doctor
   ```

   Only errors marked `✗` must be fixed. Hints marked `!` mean a feature is not available yet; the app still starts.

2. Start the server:

   ```bash
   uv run eeeyse serve
   ```

3. Open <http://127.0.0.1:8770/> in your browser. Press `Ctrl+C` to stop.

The server listens on `127.0.0.1` only; other computers on your network cannot reach it.

## Configure models

On first visit, a banner asks you to configure models. Open Settings (<http://127.0.0.1:8770/settings>):

1. Under 「服务商」 (Providers), pick a provider, paste your API key and click 「测试」 (Test).
2. Under 「角色模型」 (Role models), choose a provider and model for each role. At minimum, set the Concierge (主管) and the Domain Expert (领域专家) so that group chat works.
3. Use 「试一试」 (Try it) to send a message and check that the role answers.

API keys are stored in the system keyring (macOS Keychain, Windows Credential Manager), never in files or the database. The page only shows the last 4 characters.

## Example task and data

"GitHub AI Daily" appears on the workbench on first start. In Settings → GitHub data acquisition, save your own GitHub personal access token with read access to public repositories. It is stored in the system keyring.

The optional acquisition plugin fetches today's snapshot and README excerpts in the background. The page is available immediately; refresh after acquisition completes. While the service stays open, it checks daily at 09:30 Asia/Shanghai. Successful runs are reused, and failures or rate limits appear in Settings and System. Data stays under this project's `data/`; no separate daily-report repository is required.

Snapshots and README excerpts are integrated. Seed briefs, rules and full example-task content continue in the next migration; hot-topic signals still use the delivery contract. See the [CHANGELOG](CHANGELOG.md) for progress.

## Update

```bash
git pull
uv sync
```

Then restart the server. Database schema changes are migrated automatically on start; existing data is kept.

## Data and privacy

| What | Where |
|---|---|
| Database (tasks, chat, profile, usage) | `data/eeeyse.db` |
| Research room files and experiment outputs | `data/rooms/` |
| API keys | System keyring, service name `eeeyse` |
| Personal config (optional) | `config.toml`, copied from `config.example.toml` |

`data/` and `config.toml` are not tracked by git. When a model is called, the relevant task data, conversation and profile are sent to the provider you configured. The acquisition plugin sends authenticated read requests only to the official GitHub API.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Port 8770 is already in use | eeeyse may already be running; just open the page. Or use `uv run eeeyse serve --port 8771` |
| No reply in group chat; "no available model" | In Settings, choose models for the Concierge and the Domain Expert; make sure the provider is enabled and has a key |
| Provider test fails | Check the key and Base URL; OpenAI-compatible Base URLs usually end with `/v1` |
| Research room says level-B experiments are unavailable on Windows | Level-B experiments rely on the macOS sandbox and are disabled on Windows; level-A analysis still works |
| Not sure what is wrong | Run `uv run eeeyse doctor` and follow the hints |

## Documentation

The documentation is in Chinese.

- [User guide](docs/用户指南/README.md)
- [Architecture and roadmap](docs/总体规划.md); decision records in [`docs/adr/`](docs/adr/)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## License

[MIT](LICENSE)
