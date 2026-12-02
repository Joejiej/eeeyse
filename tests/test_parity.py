"""对账：从数据库算出的日榜，必须与现有流水线产出的 data/board.json 一致。"""
import json
from itertools import groupby

import pytest

from eeeyse.data.sources.github import boards
from eeeyse.core import config
from eeeyse.core import db
from eeeyse.data.sources.github import ingest
from conftest import ROOT

BOARD = config.load(ROOT).board
config.load.cache_clear()


def groups(rows, key):
    """同值并列的名次顺序不作要求：按值分组后比较集合。"""
    return [(k, sorted(r["full_name"] for r in g)) for k, g in groupby(rows, key=lambda r: r[key])]


@pytest.mark.skipif(not BOARD.exists(), reason="没有 board.json")
def test_matches_legacy_board(tmp_path):
    config.load.cache_clear()
    cfg = config.load(ROOT)
    con = db.connect(cfg, path=tmp_path / "parity.db")
    db.migrate(con, cfg)
    ingest.ingest_all(con, cfg)
    old = json.loads(BOARD.read_text(encoding="utf-8"))
    new = boards.daily(con, cfg, old["date"])
    for k in ("date", "universe_size", "growth_mode", "baseline_date", "prev_hours"):
        assert new[k] == old[k], k
    assert groups(new["top"], "stars") == groups(old["top"], "stars")
    assert groups(new["growth"], "delta") == groups(old["growth"], "delta")
    for cat, oc in old["categories"].items():
        nc = new["categories"][cat]
        assert nc["count"] == oc["count"], cat
        assert groups(nc["top"], "stars") == groups(oc["top"], "stars"), cat
        assert groups(nc["growth"], "delta") == groups(oc["growth"], "delta"), cat
