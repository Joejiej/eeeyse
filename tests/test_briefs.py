"""日报项目的自动速读与原始描述译文：编辑起草、审校核对、错误回填；模型调用用桩。"""
import json
from types import SimpleNamespace

import pytest

from eeeyse.features.daily import briefs
from conftest import make_root, open_db

CARD = {"tagline": "一句话", "what": "做什么", "highlights": ["亮点一", "亮点二", "亮点三"], "audience": "开发者", "caution": "需要 Docker"}
CARD_EN = {"tagline": "One line", "what": "What", "highlights": ["a", "b", "c"], "audience": "devs", "caution": "Needs Docker"}


class Fake:
    def __init__(self, review_ok=True):
        self.calls, self.review_ok = [], review_ok

    def __call__(self, con, role, prompt, *, system="", schema=None, **kw):
        self.calls.append(SimpleNamespace(role=role, prompt=prompt, system=system, kw=kw))
        if "<repo_brief_task>" in system:
            data = {"zh": CARD, "en": CARD_EN}
        elif "<repo_brief_review_task>" in system:
            data = {"ok": self.review_ok, "issues": [] if self.review_ok else ["数字 200 在 README 里找不到"]}
        else:
            data = {"zh": "能通过 50+ 项测试的工具"}
        return SimpleNamespace(ok=True, data=data, model="fake", latency_ms=1, errors=[])


@pytest.fixture
def con(tmp_root):
    _, c = open_db(make_root(tmp_root))
    return c


def test_brief_written_and_reviewed(con):
    f = Fake()
    out = briefs.run_batch(con, {"mode": "brief", "items": [{"name": "a/b", "description": "desc", "readme": "# A\nNeeds Docker",
                                                              "errors": ["亮点只有 2 条"]}]}, run=f)
    r = out["results"][0]
    assert r["ok"] and r["zh"]["tagline"] == "一句话" and r["en"]["caution"] == "Needs Docker"
    assert [c.role for c in f.calls] == ["editor", "reviewer"]
    assert "<readme>" in f.calls[0].prompt and "<fix_errors>" in f.calls[0].prompt and "亮点只有 2 条" in f.calls[0].prompt
    assert f.calls[0].kw["module"] == "github-ai" and f.calls[0].kw["purpose"] == "repo_brief"
    assert '"tagline": "一句话"' in f.calls[1].prompt


def test_review_rejects_and_missing_readme(con):
    out = briefs.run_batch(con, {"mode": "brief", "items": [{"name": "a/b", "description": "d", "readme": "x"},
                                                              {"name": "c/d", "description": "d", "readme": ""}]}, run=Fake(review_ok=False))
    r1, r2 = out["results"]
    assert not r1["ok"] and r1["review"]["issues"] == ["数字 200 在 README 里找不到"]
    assert not r2["ok"] and "没有 README 摘录" in r2["error"]


def test_translate_and_bad_mode(con):
    f = Fake()
    out = briefs.run_batch(con, {"mode": "translate", "items": [{"name": "a/b", "description": "A tool. 50+ tests passed."}]}, run=f)
    assert out["results"][0] == {"name": "a/b", "ok": True, "zh": "能通过 50+ 项测试的工具"}
    assert "<desc_translate_task>" in f.calls[0].system and "<readme>" not in f.calls[0].prompt
    with pytest.raises(briefs.BriefError):
        briefs.run_batch(con, {"mode": "x", "items": []})
    json.dumps(out)
