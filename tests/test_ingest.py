import json

import pytest

from eeeyse.data.sources.github import boards
from eeeyse.data.sources.github import ingest
from conftest import make_root, open_db


def snap(day, repos, fresh=None, captured=None):
    return {"date": day, "captured_at": captured or f"{day}T09:30:00+08:00", "universe_size": len(repos),
            "repos": repos, "fresh": fresh or []}


def repo(name, stars, cat="agent", **kw):
    return {"full_name": name, "url": f"https://github.com/{name}", "stars": stars, "category": cat, **kw}


def test_idempotent_and_conflict(tmp_root):
    root = make_root(tmp_root, {"2026-01-01.json": snap("2026-01-01", [repo("a/x", 10)])})
    cfg, con = open_db(root)
    assert ingest.ingest_all(con, cfg) == {"2026-01-01.json": "imported"}
    assert ingest.ingest_all(con, cfg) == {"2026-01-01.json": "unchanged"}
    # 同一天、采集时间相同、内容不同 → 拒收
    (root / "data/snapshots/2026-01-01.json").write_text(json.dumps(snap("2026-01-01", [repo("a/x", 11)])), encoding="utf-8")
    with pytest.raises(ingest.IngestError):
        ingest.ingest_all(con, cfg)
    assert ingest.ingest_all(con, cfg, force=True) == {"2026-01-01.json": "replaced"}
    assert con.execute("SELECT stars FROM repo_stat").fetchone()[0] == 11
    # 同一天重新采集（采集时间更晚）→ 自动替换
    (root / "data/snapshots/2026-01-01.json").write_text(json.dumps(
        snap("2026-01-01", [repo("a/x", 12)], captured="2026-01-01T11:00:00+08:00")), encoding="utf-8")
    assert ingest.ingest_all(con, cfg) == {"2026-01-01.json": "replaced"}
    assert con.execute("SELECT stars FROM repo_stat").fetchone()[0] == 12
    # 采集时间倒退 → 拒收
    (root / "data/snapshots/2026-01-01.json").write_text(json.dumps(
        snap("2026-01-01", [repo("a/x", 13)], captured="2026-01-01T08:00:00+08:00")), encoding="utf-8")
    with pytest.raises(ingest.IngestError):
        ingest.ingest_all(con, cfg)


def test_rejects_bad_snapshot(tmp_root):
    root = make_root(tmp_root, {"2026-01-01.json": {"date": "2026-01-01", "repos": []}})
    cfg, con = open_db(root)
    with pytest.raises(ingest.IngestError):
        ingest.ingest_all(con, cfg)


def test_delta_exclude_and_override(tmp_root):
    root = make_root(tmp_root, {
        "2026-01-01.json": snap("2026-01-01", [repo("a/x", 100), repo("b/y", 50), repo("c/z", 10)]),
        "2026-01-02.json": snap("2026-01-02", [repo("a/x", 130), repo("b/y", 90), repo("c/z", 500), repo("d/new", 5)],
                                captured="2026-01-02T10:30:00+08:00"),
    }, legacy={"exclude": {"c/z": "noise"}, "category_overrides": {"b/y": "model"}})
    cfg, con = open_db(root)
    ingest.ingest_all(con, cfg)
    b = boards.daily(con, cfg)
    assert b["growth_mode"] == "snapshot_delta" and b["baseline_date"] == "2026-01-01" and b["prev_hours"] == 25.0
    assert [(r["full_name"], r["delta"]) for r in b["growth"]] == [("b/y", 40), ("a/x", 30)]
    assert "c/z" not in {r["full_name"] for r in b["top"]}
    assert [r["full_name"] for r in b["categories"]["model"]["top"]] == ["b/y"]
    assert b["categories"]["agent"]["count"] == 2


def test_day0_uses_fresh_window(tmp_root):
    root = make_root(tmp_root, {"2026-01-01.json": snap(
        "2026-01-01", [repo("a/x", 100)],
        fresh=[repo("n/one", 300, age_days=3, stars_per_day=100.0), repo("n/two", 100, age_days=1, stars_per_day=100.4)])})
    cfg, con = open_db(root)
    ingest.ingest_all(con, cfg)
    b = boards.daily(con, cfg)
    assert b["growth_mode"] == "new_repo_velocity"
    assert [(r["full_name"], r["delta"]) for r in b["growth"]] == [("n/two", 100), ("n/one", 100)]  # 同为 100 时按原始日均（100.4 > 100.0）
