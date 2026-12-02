import json
import shutil
import os
from pathlib import Path

import pytest

from eeeyse.core import config
from eeeyse.core import db

os.environ.setdefault("EEEYSE_AUTOPILOT", "off")      # 测试里不启动后台编排器；需要时测试直接调用 autopilot.advance

import eeeyse.app  # noqa: E402,F401 —— 组装层：登记事件订阅、模型上下文提供者等，测试与正式运行一致

ROOT = Path(__file__).resolve().parent.parent


def make_root(tmp: Path, snaps: dict[str, dict] | None = None, legacy: dict | None = None) -> Path:
    (tmp / "config.toml").write_text(
        '[paths]\ndb = "data/eeeyse.db"\n'
        '[sources.github_ai]\nsnapshots = "data/snapshots"\nrules = "data/config.json"\n'
        'board = "data/board.json"\nsummaries = "data"\ndaily_url = "http://127.0.0.1:8765/"\n'
        '[models.presets]\ngpt = ["gpt-5", "gpt-5-mini", "gpt-4.1"]\n', encoding="utf-8")
    shutil.copytree(ROOT / "migrations", tmp / "migrations")
    (tmp / "data" / "snapshots").mkdir(parents=True)
    for name, snap in (snaps or {}).items():
        (tmp / "data" / "snapshots" / name).write_text(json.dumps(snap), encoding="utf-8")
    if legacy is not None:
        (tmp / "data" / "config.json").write_text(json.dumps(legacy), encoding="utf-8")
    return tmp


@pytest.fixture
def tmp_root(tmp_path):
    old_root = config.ROOT
    config.load.cache_clear()
    yield tmp_path
    config.ROOT = old_root
    config.load.cache_clear()


def open_db(root: Path):
    config.ROOT = root            # 让不带参数的 config.load()（如读取模型预设）也用临时配置
    config.load.cache_clear()
    cfg = config.load(root)
    con = db.connect(cfg)
    db.migrate(con, cfg)
    return cfg, con
