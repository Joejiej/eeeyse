"""读取配置。优先读个人的 config.toml（不入库），没有时读入库的模板 config.example.toml。

路径支持 ~；相对路径相对项目根目录。
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

ROOT = Path(os.environ.get("EEEYSE_ROOT") or Path(__file__).resolve().parents[2])
CONFIG_FILES = ("config.toml", "config.example.toml")


@dataclass(frozen=True)
class Config:
    root: Path
    db: Path
    migrations: Path
    snapshots: Path        # 模块 github_ai 的快照目录（只读）
    legacy_config: Path    # 模块 github_ai 的人工规则（只读）
    board: Path            # 对账用的旧版日榜
    summaries_dir: Path
    daily_url: str         # 原日报页面（外部链接）
    top_n: int
    category_growth_n: int
    new_window_days: int
    baseline_slack_days: int
    model_presets: dict = field(default_factory=dict)   # {"gpt": ["gpt-5", ...]}
    sources: dict = field(default_factory=dict)


def config_file(base: Path) -> Path | None:
    """实际生效的配置文件；两个都没有时返回 None（全部用默认值）。"""
    return next((base / n for n in CONFIG_FILES if (base / n).is_file()), None)


def _path(base: Path, value: str) -> Path:
    p = Path(os.path.expanduser(value))
    return p if p.is_absolute() else base / p


@cache
def load(root: Path | None = None) -> Config:
    base = Path(root) if root else ROOT
    path = config_file(base)
    raw = {}
    if path:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    p, b, per = raw.get("paths", {}), raw.get("board", {}), raw.get("period", {})
    src = raw.get("sources", {}).get("github_ai", {})
    return Config(
        root=base,
        db=Path(os.environ.get("EEEYSE_DB") or _path(base, p.get("db", "data/eeeyse.db"))),
        migrations=base / "migrations",
        snapshots=_path(base, src.get("snapshots", "data/snapshots")),
        legacy_config=_path(base, src.get("rules", "data/config.json")),
        board=_path(base, src.get("board", "data/board.json")),
        summaries_dir=_path(base, src.get("summaries", "data")),
        daily_url=str(src.get("daily_url", "")),
        top_n=int(b.get("top_n", 10)),
        category_growth_n=int(b.get("category_growth_n", 5)),
        new_window_days=int(b.get("new_window_days", 14)),
        baseline_slack_days=int(per.get("baseline_slack_days", 2)),
        model_presets={k: [str(m) for m in v] for k, v in (raw.get("models", {}).get("presets") or {}).items()
                       if isinstance(v, list)},
        sources={k: v for k, v in (raw.get("sources") or {}).items() if isinstance(v, dict)},
    )
