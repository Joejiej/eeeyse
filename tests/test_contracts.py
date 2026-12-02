"""交付契约测试（《总体规划》§3.9，ADR-0003、ADR-0010）：固定样例必须始终能被接收，格式变更要升版本。

样例在 tests/contracts/；契约定义见《模块/02-数据接入》。改了交付校验导致这里失败，说明对外格式变了。
"""
import json
from pathlib import Path

from eeeyse.data.intake import items as intake_items
from eeeyse.data.intake import signals as intake_signals
from eeeyse.features.hot import service as hot
from conftest import open_db
from test_autopilot import _ready, con  # noqa: F401
from test_report import root, snaps  # noqa: F401
from test_settings import mem_keyring  # noqa: F401

SAMPLES = Path(__file__).parent / "contracts"


def _sample(name: str, rid: str) -> dict:
    return json.loads((SAMPLES / name).read_text(encoding="utf-8").replace("__REQUEST_ID__", rid))


def test_batch_v1_contract(con, monkeypatch):  # noqa: F811
    wid, req, _ = _ready(con, monkeypatch)
    spec = json.load(open(req["outbox_file"], encoding="utf-8"))
    assert spec["schema"] == "eeeyse.data_request/1" and spec["delivery"]["batch_schema"] == "eeeyse.batch/1"
    assert spec["delivery"]["push"]["url"].endswith(f"/api/inbox/{req['id']}") and spec["delivery"]["push"]["header"] == "X-Eeeyse-Request-Token"
    assert spec["delivery"]["file"]["files"][0].startswith("manifest.json") and spec["delivery"]["file"]["files"][-1].startswith("_READY")
    res = intake_items.receive(con, req, _sample("batch_v1.json", req["id"]), "push")
    assert res["status"] == "accepted" and res["items"] == 3, res
    assert intake_items.receive(con, req, _sample("batch_v1.json", req["id"]), "push")["replay"]


def test_signals_v1_contract(root, mem_keyring):  # noqa: F811
    from eeeyse.data.sources.github import ingest
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    req = hot.issue(c, "github-ai")
    spec = json.load(open(req["outbox_file"], encoding="utf-8"))
    assert spec["schema"] == "eeeyse.signal_request/1" and spec["delivery"]["batch_format"]["schema"] == "eeeyse.signals/1"
    assert spec["delivery"]["push"]["url"].endswith(f"/api/hot/inbox/{req['id']}")
    assert {"channel", "name", "tier", "kind"} <= set(spec["sources"][0])
    r = intake_signals.check_token(c, req["id"], spec["token"])
    res = intake_signals.receive(c, r, _sample("signals_v1.json", req["id"]), "push")
    assert res["status"] == "accepted" and res["signals"] == 3, res
    got = {s["source"]: s for s in intake_signals.signals_of_day(c, "github-ai", "2026-11-25")}
    assert got["arXiv"]["tier"] == 1 and got["arXiv"]["evidence_id"] == "ev-0001"            # 追溯字段保留
    assert got["某博客"]["listed"] is False and got["某博客"]["tier"] == 3
