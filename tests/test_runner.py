import io
import json
import urllib.error

import pytest

from eeeyse.llm import settings
from eeeyse.llm import client as llm
from eeeyse.llm import runner
from eeeyse.llm import usage
from conftest import make_root, open_db
from test_settings import SECRET, mem_keyring  # noqa: F401

SCHEMA = {"type": "object", "required": ["title", "tags"],
          "properties": {"title": {"type": "string", "maxLength": 20},
                         "tags": {"type": "array", "minItems": 1, "items": {"type": "string"}}}}


@pytest.fixture
def con(tmp_root, mem_keyring):  # noqa: F811
    cfg, c = open_db(make_root(tmp_root))
    settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    settings.set_key(c, "custom-gw", SECRET)
    settings.update_role(c, "editor", provider_id="custom-gw", model="gpt-main",
                         fallback_provider="custom-gw", fallback_model="gpt-fb")
    return c


def reply(text, tin=10, tout=5):
    return {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": tin, "completion_tokens": tout}}


def http_error(code, msg):
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps({"error": {"message": msg}}).encode()))


def test_validate_and_parse():
    assert runner.validate({"title": "x", "tags": ["a"]}, SCHEMA) == []
    errs = runner.validate({"title": 3, "tags": []}, SCHEMA)
    assert any("title" in e for e in errs) and any("至少 1" in e for e in errs)
    assert runner.validate({"tags": ["a"]}, SCHEMA) == ["$.title 缺失"]
    assert runner.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert runner.parse_json('好的：{"a": 2} 以上') == {"a": 2}
    assert runner.validate(True, {"type": "integer"}) == ["$ 应为 integer"]


def test_plain_run_records_usage(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or reply("你好"))
    r = runner.run(con, "editor", "打个招呼", system="你是编辑", purpose="ask")
    assert r.ok and r.text == "你好" and r.model == "gpt-main" and not r.used_fallback
    sys = seen[0]["messages"][0]
    assert sys["role"] == "system" and "Editor of eeeyse" in sys["content"]
    c = sys["content"]
    assert c.index("Editor of eeeyse") < c.index("你是编辑") < c.index("<runtime_context>")    # 角色 → 调用方要求 → 运行时上下文
    assert "your_role: editor" in c and "call_purpose: ask" in c
    row = con.execute("SELECT role, purpose, model, ok, tokens_in, tokens_out FROM llm_call").fetchone()
    assert tuple(row) == ("editor", "ask", "gpt-main", 1, 10, 5)


def test_structured_retry_then_ok(con, monkeypatch):
    env = lambda result: json.dumps({"status": "done", "result": result, "open_questions": [], "flags": []}, ensure_ascii=False)
    outs = iter(['不是 JSON', env({"title": "这是一个明显超过二十个字符长度限制的过长标题示例文本", "tags": ["a"]}),
                 env({"title": "短标题", "tags": ["ai"]})])
    bodies = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: bodies.append(body) or reply(next(outs)))
    r = runner.run(con, "editor", "给个标题", schema=SCHEMA)
    assert r.ok and r.data == {"title": "短标题", "tags": ["ai"]} and r.attempts == 3 and r.status == "done"
    assert bodies[0]["response_format"] == {"type": "json_object"}
    assert "不符合要求" in bodies[2]["messages"][-1]["content"]          # 第三次带着上次的错误
    oks = [x[0] for x in con.execute("SELECT ok FROM llm_call ORDER BY id")]
    assert oks == [0, 0, 1]


def test_fallback_on_http_error(con, monkeypatch):
    def fake(url, h, body, timeout=90):
        if body["model"] == "gpt-main":
            raise http_error(503, f"overloaded {SECRET}")
        return reply("备用回答")
    monkeypatch.setattr(llm, "post_json", fake)
    r = runner.run(con, "editor", "hi")
    assert r.ok and r.used_fallback and r.model == "gpt-fb"
    assert any("503" in e and SECRET not in e for e in r.errors)
    rows = con.execute("SELECT model, ok, is_fallback FROM llm_call ORDER BY id").fetchall()
    assert [tuple(x) for x in rows] == [("gpt-main", 0, 0), ("gpt-fb", 1, 1)]
    assert SECRET not in json.dumps([dict(x) for x in con.execute("SELECT * FROM llm_call")])


def test_unconfigured_role_raises(con):
    with pytest.raises(runner.RunError):
        runner.run(con, "reviewer", "hi")


def test_usage_summary(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: reply("ok", 100, 20))
    runner.run(con, "editor", "a")
    runner.run(con, "editor", "b")
    settings.update_role(con, "analyst", provider_id="custom-gw", model="gpt-x")
    runner.run(con, "analyst", "c")
    s = usage.summary(con, 7)
    assert s["total"]["calls"] == 3 and s["total"]["tokens_in"] == 300 and s["total"]["ok"] == 3
    assert s["by_role"][0] == {**s["by_role"][0], "role": "editor", "calls": 2}
    assert {m["model"] for m in s["by_model"]} == {"gpt-main", "gpt-x"}
    assert len(s["recent"]) == 3 and s["recent"][0]["role"] == "analyst"


def test_role_test_is_recorded(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: reply("OK", 12, 1))
    settings.test_role(con, "editor")
    rows = con.execute("SELECT purpose, is_fallback, ok FROM llm_call ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("role_test", 0, 1), ("role_test", 1, 1)]


def test_role_prompt_is_sent(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or reply("我是 eeeyse 的主管"))
    settings.update_role(con, "concierge", provider_id="custom-gw", model="gpt-x")
    runner.run(con, "concierge", "介绍一下你自己", system="额外要求：一句话")
    sys = seen[0]["messages"][0]
    assert sys["role"] == "system" and "Concierge of eeeyse" in sys["content"] and "do not present yourself as any other product" in sys["content"]
    assert "额外要求：一句话" in sys["content"] and "<runtime_context>" in sys["content"]
    assert runner.role_prompt("embedding") == ""                    # 嵌入角色没有提示词
    assert all(runner.role_prompt(r) for r in ("concierge", "steward", "analyst", "editor", "expert", "reviewer", "operator", "architect"))


def test_needs_input_and_envelope_rules(con, monkeypatch):
    outs = iter([
        json.dumps({"status": "blocked", "result": None, "open_questions": [], "flags": []}),        # 没写原因 → 重试
        json.dumps({"status": "needs_input", "result": None, "open_questions": ["用哪天的快照做基线？"], "flags": []}),
    ])
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: reply(next(outs)))
    r = runner.run(con, "editor", "写速读卡", schema=SCHEMA)
    assert r.ok and r.status == "needs_input" and r.data is None and r.open_questions == ["用哪天的快照做基线？"]
    assert r.attempts == 2


def test_contract_and_runtime_context_in_prompt(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or reply(
        json.dumps({"status": "done", "result": {"title": "t", "tags": ["x"]}, "open_questions": [], "flags": ["README 未注明许可证"]})))
    r = runner.run(con, "editor", "写速读卡", schema=SCHEMA, module="github-ai", task_id="t-42")
    c = seen[0]["messages"][0]["content"]
    assert "<output_contract>" in c and '"needs_input"' in c and "module: github-ai" in c and "task_id: t-42" in c
    assert r.flags == ["README 未注明许可证"]


def test_without_envelope(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda *a, **k: reply('{"title": "t", "tags": ["x"]}'))
    r = runner.run(con, "editor", "x", schema=SCHEMA, use_envelope=False)
    assert r.ok and r.data == {"title": "t", "tags": ["x"]} and r.status is None


def test_expert_and_editor_prompts_cover_profile_review():
    from eeeyse.llm import schemas
    ex = runner.role_prompt("expert")
    for marker in ("<using_the_user_profile>", "<draft_review>", "Draft review tasks return JSON", '"deemphasize"', '"depth"'):
        assert marker in ex
    ed = runner.role_prompt("editor")
    assert "<applying_expert_proposals>" in ed and "revision proposal" in ed
    sample = {"overall": "偏基础，需加深实现细节", "corrections": [],
              "emphasize": [{"section": "for_you", "why": "用户在做 Agent 工程化", "how": "结合评估流程举例"}],
              "deemphasize": [{"section": "learn", "why": "用户已熟悉 RAG", "action": "shorten"}],
              "depth": {"current": "too_basic", "target": "深入", "skip_explaining": ["RAG 是什么"], "add_detail_on": ["训练链路"], "reason": "AI 中级、偏好深入"},
              "edits": [{"field": "what", "change": "rewrite", "suggestion": "…", "basis": "profile:reading_depth"}]}
    assert runner.validate(sample, schemas.EXPERT_DRAFT_REVIEW) == []
    assert runner.validate({**sample, "depth": {**sample["depth"], "current": "ok"}}, schemas.EXPERT_DRAFT_REVIEW)


def test_timeout_is_passed_through(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(timeout) or reply("ok"))
    runner.run(con, "editor", "hi")
    runner.run(con, "editor", "hi", timeout=240)
    assert seen == [llm.TIMEOUT, 240]
