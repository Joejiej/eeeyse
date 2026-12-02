<div align="center">

<img src="docs/images/logo.svg" width="72" alt="eeeyse logo">

# eeeyse

**An AI research team that runs on your own computer**

A Concierge leads, a Domain Expert keeps it honest, and together they watch one field for you every day: organize the data, write the daily report, answer follow-ups, and dig deeper in research rooms.

[![CI](https://github.com/Joejiej/eeeyse/actions/workflows/ci.yml/badge.svg)](https://github.com/Joejiej/eeeyse/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Joejiej/eeeyse?color=4f46e5)](https://github.com/Joejiej/eeeyse/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey)

[简体中文](README.md) · English

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
  <img alt="eeeyse task page: the GitHub AI daily report on the left, and a research-room proposal from the Domain Expert in the team chat on the right" src="docs/images/hero-light.webp">
</picture>

> [!NOTE]
> The interface and most documentation are in Chinese. Models can answer in any language you ask in.

## Why eeeyse

There is too much information and too little worth reading. General chat assistants make you explain the context every time; feeds and leaderboards give you data without judgment.

eeeyse hands one field of interest to a standing AI team:

- **Division of labor**: the Concierge understands what you need and assigns work; data steward, analyst, editor and reviewer work in the background; the Domain Expert makes the professional calls. You only talk to the Concierge and the Expert.
- **Grounded**: numbers in project briefs must come from the source, and the reviewer checks them line by line. The Expert cites the basis for each judgment and labels anything beyond the material as "domain knowledge".
- **Remembers you**: a profile records your interests and preferences, and shapes both the daily layout and the Expert's answers. Every profile change needs your approval.
- **Local**: data stays on your machine, models use your own API keys, and the server listens on `127.0.0.1` only.

## Quick start

You need macOS or Windows, [Git](https://git-scm.com/downloads), [uv](https://docs.astral.sh/uv/), and an API key from at least one model provider.

```bash
git clone https://github.com/Joejiej/eeeyse.git
cd eeeyse
uv sync                 # install dependencies; uv fetches Python 3.12+ if needed
uv run eeeyse doctor    # self-check: what is ready and what still needs setup
uv run eeeyse serve     # start
```

Open <http://127.0.0.1:8770/>. Follow the banner to Settings, add an API key, and choose models for the Concierge (主管) and the Domain Expert (领域专家). That's it.

<details>
<summary>Don't have uv yet?</summary>

macOS:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Open a new terminal and run `uv --version`. See the [uv docs](https://docs.astral.sh/uv/getting-started/installation/) for other methods.

</details>

In `doctor`, `✗` marks errors you must fix; `!` only means a feature is not available yet and does not block startup.

## Features

### Work tasks: one topic, one team

Create a task on the workbench. The Concierge asks a few questions and drafts a task charter. Once you confirm, the team is assembled, data is defined and requested, a trial run is checked, and the task then runs every day.

<img alt="Workbench: task cards with status, team members and today's highlight" src="docs/images/workbench.webp">

### Daily, weekly and monthly reports

Every day eeeyse picks what is worth reading: growth leaders, category boards and new projects. Each project gets a brief (what it is, highlights, who it is for, caveats), and the Domain Expert writes a daily commentary. Weekly and monthly reports summarize each period.

<img alt="Daily report: fastest-growing project, top-10 growth cards and briefs" src="docs/images/daily.webp">

### Group chat and research rooms

Press `⌘J` (`Ctrl+J` on Windows) or click 「问团队」 on any page to open the team chat. The Concierge answers by default; `@领域专家` asks the Expert.

To go deeper, ask the Expert to open a **research room**. It freezes the data as of that day, lets you pin items and upload files, and runs experiments the Expert proposes once you approve them. The Expert then drafts a report, the reviewer checks it, and you finalize it. Rooms are isolated: nothing flows back to the task or your profile until you click "adopt".

### Domain hot topics

Signals such as papers, official blogs and community threads are clustered into topics. Heat is computed from independent sources, source tier and growth; topics with a primary source rank first. Each topic gets a topic card and an Expert comment.

### Bring your own models

Built in: Anthropic, OpenAI, OpenRouter, Google Gemini, DeepSeek, Moonshot, Alibaba Bailian, Zhipu, and local Ollama, plus any OpenAI-compatible service. Pick a model per role, with an optional fallback; usage is tracked by role and day.

<img alt="Settings: provider cards to add an API key and test the connection" src="docs/images/settings.webp">

## Example task: GitHub AI Daily

On first start the workbench includes an example task that tracks the growth of AI model, agent and tooling projects on GitHub.

To feed it data, add a GitHub personal access token under 「GitHub 数据采集」 in Settings (read access to public repositories is enough). Each start then fills in today's data in the background, and while the server is running it updates daily at 09:30 (UTC+8). The first collection takes a few minutes; the pages are usable meanwhile, just refresh when the data arrives.

> [!NOTE]
> The example task's briefs, translations and rules are still being moved into eeeyse (see [Roadmap](#roadmap), v0.20). Until then, a fresh install shows the boards and growth data, and project cards show the original GitHub description marked 「速读待补」 (brief pending).

## How it works

```mermaid
flowchart LR
  subgraph Data
    A[Acquisition<br/>GitHub snapshots, READMEs] --> I[Intake<br/>validate and store]
    S[Hot-topic signals<br/>delivered per request] --> I
  end
  subgraph Team
    I --> D[Data steward · Analyst]
    D --> E[Editor · Reviewer]
    E --> X[Domain Expert]
    M[Concierge] <--> X
  end
  X --> R[Daily · Weekly · Monthly · Hot topics]
  M <--> U((You))
  X <--> U
  U -. adopt .-> P[Profile and expert memory]
  P -.-> M
```

eeeyse is a layered modular monolith: FastAPI serves the local app, SQLite stores the data, and feature modules collaborate through public interfaces and domain events. Architecture and decision records (in Chinese) are in [the master plan](docs/总体规划.md) and [`docs/adr/`](docs/adr/).

## Data and privacy

| What | Where |
|---|---|
| Tasks, chat, profile, usage | `data/eeeyse.db` |
| Research room materials and experiment outputs | `data/rooms/` |
| Example task snapshots and README excerpts | under `data/`, configurable |
| Model API keys, GitHub token | System keyring: macOS Keychain / Windows Credential Manager, service name `eeeyse` |
| Personal config (optional) | `config.toml`, copied from `config.example.toml` |

`data/` and `config.toml` are not tracked by git. When a model is called, the relevant task data, conversation and profile go to the provider you configured; when collecting example data, eeeyse reads public GitHub repositories with your token. Nothing is sent anywhere else.

## Update

```bash
git pull
uv sync
```

Then restart. Database schema changes migrate automatically on start; existing data is kept.

## FAQ

<details>
<summary>Port 8770 is already in use</summary>

eeeyse may already be running; just open the page. Or use another port: `uv run eeeyse serve --port 8771`.
</details>

<details>
<summary>No reply in group chat; "no available model"</summary>

In Settings, choose models for the Concierge and the Domain Expert, and make sure the provider is enabled and has a key. Use 「试一试」 (Try it) at the bottom of Settings to test a role directly.
</details>

<details>
<summary>Provider connection test fails</summary>

Check the key and Base URL. OpenAI-compatible Base URLs usually end with `/v1`; if it is missing, the test retries with it added. The test only lists models and costs no tokens.
</details>

<details>
<summary>Research room says level-B experiments are unavailable on Windows</summary>

Level-B experiments run the Expert's Python code in a sandbox that relies on macOS `sandbox-exec`, so they are disabled on Windows. Level-A analysis works on both platforms.
</details>

<details>
<summary>The example task never gets data</summary>

Make sure a GitHub token is set in Settings, then check the collection status on the System page or run `uv run eeeyse doctor`. Rate limits and network errors are shown there; click 「检查更新」 to retry.
</details>

More in the [user guide](docs/用户指南/README.md) (Chinese).

## Roadmap

| Version | What |
|---|---|
| v0.20 | Built-in briefs, translations and rules for the example task: a complete daily report out of the box |
| v0.21–v0.23 | SQLAlchemy + Alembic, Huey background jobs, unified data-source adapters |
| v0.24 | Conclusions adopted in research rooms become expert memory, cited in later answers |
| v0.25 | End-to-end tests and a real-model evaluation set |
| v0.26–v0.30 | Frontend migration to React |
| v1.0 | Frozen interfaces, stable release |

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the dev setup, code layout and commit conventions, and report security issues privately as described in [SECURITY.md](SECURITY.md).

## Acknowledgements

Built with [FastAPI](https://fastapi.tiangolo.com/), [Pydantic](https://docs.pydantic.dev/), [uv](https://docs.astral.sh/uv/), [sqlite-vec](https://github.com/asg017/sqlite-vec) and [keyring](https://github.com/jaraco/keyring).

## License

[MIT](LICENSE)
