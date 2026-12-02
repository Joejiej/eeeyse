"""启动检查：快照补导入与新鲜度判断（不触发采集）。"""
import json
from datetime import datetime
from pathlib import Path

from eeeyse.core import config, db
from eeeyse.data.sources.github import freshness
from conftest import open_db
from test_ingest import repo, snap
from test_report import root, snaps  # noqa: F401


def test_catch_up_and_status(root):  # noqa: F811
    cfg, con = open_db(root)
    r = freshness.check(con, cfg, now=datetime(2026, 11, 25, 12, 0))
    assert r["status"] == "ok" and r["latest"] == "2026-11-25" and len(r["imported"]) == 3   # 补导入全部快照
    assert "已是今天" in r["message"]
    assert freshness.check(con, cfg, now=datetime(2026, 11, 25, 12, 0))["imported"] == []    # 幂等
    w = freshness.check(con, cfg, now=datetime(2026, 11, 26, 8, 0))
    assert w["status"] == "waiting" and "09:30" in w["message"] and "2026-11-25" in w["message"]
    logs = Path(cfg.snapshots).parent.parent / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "run-2026-11-26.log").write_text("=== start ===\n  ! RemoteDisconnected -> retry\n", encoding="utf-8")
    b = freshness.check(con, cfg, now=datetime(2026, 11, 26, 11, 0))
    assert b["status"] == "behind" and "后台补齐" in b["message"] and "RemoteDisconnected" in b["message"]
    # 定时任务跑完、快照落地后，下一次启动会补导入
    (Path(cfg.snapshots) / "2026-11-26.json").write_text(json.dumps(snap("2026-11-26", [repo("a/fast", 300)],
                                                                         captured="2026-11-26T09:30:00+08:00")), encoding="utf-8")
    r2 = freshness.check(con, cfg, now=datetime(2026, 11, 26, 11, 5))
    assert r2["status"] == "ok" and r2["imported"] == ["2026-11-26.json"]
    assert con.execute("SELECT count(*) FROM event WHERE kind='startup.freshness'").fetchone()[0] == 5


def test_custom_daily_at_and_missing_source(tmp_root):
    from conftest import make_root
    r = make_root(tmp_root)
    (r / "config.toml").write_text((r / "config.toml").read_text(encoding="utf-8").replace(
        'daily_url = "http://127.0.0.1:8765/"', 'daily_url = "http://127.0.0.1:8765/"\ndaily_at = "11:00"'), encoding="utf-8")
    cfg, con = open_db(r)
    assert freshness._daily_at(cfg) == "11:00"
    assert freshness.check(con, cfg, now=datetime(2026, 11, 26, 10, 30))["status"] == "waiting"
    gone = config.Config(**{**cfg.__dict__, "snapshots": Path(tmp_root) / "nope"})
    assert freshness.check(con, gone)["status"] == "no_source"
    db.migrate(con, cfg)
