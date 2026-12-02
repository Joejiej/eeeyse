import json

import pytest
from fastapi.testclient import TestClient

from eeeyse.core import genui
from eeeyse.features.chat import service as chat
from eeeyse.core import config
from eeeyse.data.sources.github import ingest
from eeeyse import server
from eeeyse.llm import settings
from eeeyse.llm import client as llm
from conftest import make_root, open_db
from test_ingest import repo, snap
from test_settings import SECRET, mem_keyring  # noqa: F401

GOOD = {"blocks": [
    {"type": "text", "text": "今天增长最快的是 a/fast。"},
    {"type": "cards", "items": [{"title": "a/fast", "url": "https://github.com/a/fast", "subtitle": "快",
                                 "metrics": [{"label": "今日增长", "value": "+90"}], "tags": ["agent"]}]},
    {"type": "actions", "items": [{"label": "详细看看", "prompt": "@领域专家 a/fast 值得用吗？"}]},
]}


def reply(obj, tin=100, tout=50):
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": tin, "completion_tokens": tout}}


@pytest.fixture
def con(tmp_root, mem_keyring):  # noqa: F811
    root = make_root(tmp_root, {
        "2026-01-01.json": snap("2026-01-01", [repo("a/fast", 100), repo("b/slow", 500, cat="model")]),
        "2026-01-02.json": snap("2026-01-02", [repo("a/fast", 190), repo("b/slow", 505, cat="model")]),
    })
    (root / "data" / "summaries.json").write_text(json.dumps({"a/fast": {"tagline": "一个很快的 Agent 框架"}}),
                                                  encoding="utf-8")
    cfg, c = open_db(root)
    ingest.ingest_all(c, cfg)
    settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    settings.set_key(c, "custom-gw", SECRET)
    for role in ("concierge", "analyst", "expert", "reviewer"):
        settings.update_role(c, role, provider_id="custom-gw", model="gpt-main")
    return c


# ---------------------------------------------------------------- @ 解析

def test_mentions_order_dedupe_limit():
    assert chat.parse_mentions("你好") == ([], [])
    assert chat.parse_mentions("@领域专家 和 @专家 看看")[0] == ["expert"]          # 长名优先、去重
    assert chat.parse_mentions("@分析 @analyst ＠编辑 @审校")[0] == []                 # 幕后角色不是群聊成员
    got, dropped = chat.parse_mentions("@领域专家 @分析 ＠主管")
    assert got == ["expert", "concierge"] and dropped == []
    assert chat.parse_mentions("邮件 a@b.com @不存在 @嵌入模型")[0] == []


# ---------------------------------------------------------------- 组件清洗

def test_sanitize_whitelist_and_limits():
    out = genui.sanitize([
        {"type": "script", "text": "<script>"},
        {"type": "text", "text": "x" * 5000},
        {"type": "cards", "items": [{"title": "ok", "url": "javascript:alert(1)", "tags": ["t"] * 9,
                                     "metrics": [{"label": "★", "value": 3}], "evil": 1}, {"no": "title"}]},
        {"type": "table", "columns": ["a", "b"], "rows": [["1"], ["1", "2", "3"], "bad"]},
        {"type": "callout", "tone": "danger", "text": "注意"},
        {"type": "actions", "items": [{"label": "追问"}, {"x": 1}] + [{"label": f"{i}", "prompt": "p"} for i in range(5)]},
        {"type": "tags", "items": []},
        "junk",
    ])
    assert [b["type"] for b in out] == ["text", "cards", "table", "callout", "actions"]
    assert len(out[0]["text"]) == genui.LIM["text"] and out[0]["text"].endswith("…")
    card = out[1]["items"][0]
    assert "url" not in card and len(card["tags"]) == 5 and card["metrics"] == [{"label": "★", "value": "3"}]
    assert "evil" not in card and len(out[1]["items"]) == 1
    assert out[2]["rows"] == [["1", ""], ["1", "2"]]
    assert out[3]["tone"] == "info"
    assert out[4]["items"][0] == {"label": "追问", "prompt": "追问"} and len(out[4]["items"]) == 3
    assert genui.sanitize("not a list") == [] and genui.sanitize([{"type": "text", "text": "  "}]) == []
    txt = genui.blocks_text(genui.sanitize(GOOD["blocks"]))
    assert "a/fast" in txt and "+90" in txt and "详细看看" in txt


def test_schema_matches_good_reply():
    from eeeyse.llm import runner
    assert runner.validate(GOOD, genui.BLOCKS_SCHEMA) == []
    assert runner.validate({"blocks": [{"type": "video"}]}, genui.BLOCKS_SCHEMA)


# ---------------------------------------------------------------- 存储与回答

def test_post_defaults_to_concierge_and_clear(con):
    d = chat.post_user(con, "  今天怎么样  ")
    assert d["responders"] == ["concierge"] and d["message"]["text"] == "今天怎么样" and d["message"]["mentions"] == []
    d2 = chat.post_user(con, "@分析 @领域专家 看看")
    assert d2["responders"] == ["expert"]
    with pytest.raises(chat.ChatError):
        chat.post_user(con, "   ")
    assert len(chat.messages(con)) == 2
    assert chat.clear(con) == 2 and chat.messages(con) == []


def test_reply_grounded_prompt_and_storage(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append((body, timeout)) or reply(GOOD))
    m = chat.post_user(con, "今天增长最快的是谁？")["message"]
    r = chat.reply(con, "concierge", m["id"])
    assert r["ok"] and r["message"]["sender"] == "concierge" and r["message"]["name"] == "主管"
    assert [b["type"] for b in r["message"]["blocks"]] == ["text", "cards", "actions"]
    assert r["message"]["meta"]["model"] == "gpt-main" and r["message"]["meta"]["reply_to"] == m["id"]
    body, timeout = seen[0]
    sys_msg, user_msg = body["messages"][0]["content"], body["messages"][1]["content"]
    assert timeout == 180 and "<generative_ui>" in sys_msg and "<output_contract>" in sys_msg
    assert "<data_context>" in user_msg and "a/fast" in user_msg and "+90" in user_msg and "一个很快的 Agent 框架" in user_msg
    assert "今天增长最快的是谁？" in user_msg
    # 用量记录为 chat
    assert con.execute("SELECT purpose FROM llm_call ORDER BY id DESC LIMIT 1").fetchone()[0] == "chat"


def test_second_responder_sees_first_reply_but_not_later_turns(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or reply(GOOD))
    m = chat.post_user(con, "@主管 @领域专家 看看今天")["message"]
    assert chat.reply(con, "concierge", m["id"])["ok"]
    later = chat.post_user(con, "这是之后的新问题")["message"]
    assert chat.reply(con, "expert", m["id"])["ok"]
    rev_prompt = seen[1]["messages"][1]["content"]
    assert "主管 (concierge): 今天增长最快的是 a/fast" in rev_prompt
    assert "这是之后的新问题" not in rev_prompt
    assert "<research_room>" in seen[1]["messages"][0]["content"] and "<research_room>" not in seen[0]["messages"][0]["content"]
    assert later["id"] > m["id"]


def test_reply_guards_and_failures(con, monkeypatch):
    m = chat.post_user(con, "@领域专家 你好")["message"]
    with pytest.raises(chat.ChatError):
        chat.reply(con, "concierge", m["id"])                        # 没被 @
    with pytest.raises(chat.ChatError):
        chat.reply(con, "expert", 9999)
    with pytest.raises(chat.ChatError):
        chat.reply(con, "embedding", m["id"])
    with pytest.raises(chat.ChatError, match="幕后"):
        chat.reply(con, "analyst", m["id"])
    from eeeyse.llm import runner

    def no_model(*a, **k):
        raise runner.RunError("没有配置模型")
    r = chat.reply(con, "expert", m["id"], run=no_model)
    assert not r["ok"] and r["need_settings"]
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply("不是 JSON"))
    r = chat.reply(con, "expert", m["id"])
    assert not r["ok"] and not r["need_settings"] and "JSON" in r["error"]
    assert [x["sender"] for x in chat.messages(con)] == ["user"]              # 失败不入库


def test_no_snapshot_context(tmp_root, mem_keyring):  # noqa: F811
    _, c = open_db(make_root(tmp_root))
    assert "No snapshot" in chat.data_context(c)


# ---------------------------------------------------------------- 接口

@pytest.fixture
def client(tmp_root, monkeypatch, mem_keyring):  # noqa: F811
    root = make_root(tmp_root)
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    yield TestClient(server.app, base_url="http://127.0.0.1:8770")
    config.load.cache_clear()


def test_endpoints_need_token(client):
    H = {"X-Eeeyse-Token": server.TOKEN}
    d = client.get("/api/chat").json()
    assert d["messages"] == [] and d["max_mentions"] == 2 and [r["id"] for r in d["roles"]] == ["concierge", "expert"]
    assert client.post("/api/chat/messages", json={"text": "hi"}).status_code == 403
    assert client.post("/api/chat/reply", json={"role": "concierge", "message_id": 1}).status_code == 403
    assert client.delete("/api/chat").status_code == 403
    r = client.post("/api/chat/messages", json={"text": "@主管 hi"}, headers=H).json()
    assert r["responders"] == ["concierge"]
    assert client.post("/api/chat/reply", json={"role": "analyst", "message_id": r["message"]["id"]},
                       headers=H).status_code == 400
    assert client.delete("/api/chat", headers=H).json() == {"cleared": 1}


def test_pages_include_chat(client):
    for path in ("/", "/system", "/w/github-ai", "/settings", "/profile"):
        html = client.get(path).text
        assert "/static/chat.js" in html and f'name="eeeyse-token" content="{server.TOKEN}"' in html
        assert html.index("/static/genui.js") < html.index("/static/chat.js")
    assert "cx-knob" in client.get("/static/chat.js").text
    assert "EeeyseUI" in client.get("/static/genui.js").text


def test_stats_block():
    out = genui.sanitize([{"type": "stats", "title": "今日", "items": [
        {"label": "最高增长", "value": "+1715", "delta": "较昨日", "hint": "stablyai/orca", "tone": "up"},
        {"label": "候选", "value": 630, "tone": "sideways"}, {"label": "缺值"}, {"value": "无标签"}] + [
        {"label": f"x{i}", "value": "1"} for i in range(9)]}])
    st = out[0]
    assert st["title"] == "今日" and len(st["items"]) == 6
    assert st["items"][0] == {"label": "最高增长", "value": "+1715", "delta": "较昨日", "hint": "stablyai/orca", "tone": "up"}
    assert st["items"][1] == {"label": "候选", "value": "630", "tone": "flat"}
    assert "最高增长 +1715（较昨日）" in genui.blocks_text(out)


def test_mention_names_in_prompts_and_english_aliases():
    from eeeyse.features.home import service as home
    for name in ("@主管", "@领域专家"):
        assert name in chat.CHAT_SYSTEM and name in home.HOME_SYSTEM
    assert "@模块架构师" not in chat.CHAT_SYSTEM + home.HOME_SYSTEM and "@分析" not in home.HOME_SYSTEM
    assert "MENTION_HINT" not in chat.CHAT_SYSTEM + home.HOME_SYSTEM
    assert chat.parse_mentions("@Domain Expert 和 @Analyst")[0] == ["expert"]


# ---------------------------------------------------------------- 群聊里开研讨室

def test_expert_proposes_room_and_user_opens_it(con, monkeypatch):
    from eeeyse.features.rooms import service as rooms
    prop = dict(GOOD, room={"title": "a/fast 值不值得用", "question": "a/fast 和 b/slow 选哪个？", "pins": ["a/fast", "B/SLOW", "ghost/x"]})
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply(prop))
    m = chat.post_user(con, "@领域专家 开个研讨室比较一下 a/fast 和 b/slow")["message"]
    em = chat.reply(con, "expert", m["id"])["message"]
    assert em["meta"]["room"]["pins"] == ["a/fast", "B/SLOW", "ghost/x"] and "room_id" not in em["meta"]
    assert rooms.list_rooms(con, "github-ai") == []                                   # 用户点击前不创建
    cm = chat.reply(con, "concierge", chat.post_user(con, "你好")["message"]["id"])["message"]
    assert "room" not in cm["meta"]                                                   # 只有专家能提议
    with pytest.raises(chat.ChatError, match="找不到"):
        chat.open_room(con, cm["id"])
    out = chat.open_room(con, em["id"])
    rm = out["room"]
    assert not out["existing"] and out["missed_pins"] == ["ghost/x"]
    assert rm["title"] == "a/fast 值不值得用" and rm["question"] == "a/fast 和 b/slow 选哪个？"
    assert [x["ref"] for x in rm["materials"] if x["kind"] == "item"] == ["a/fast", "b/slow"]
    note = [x for x in rm["materials"] if x["kind"] == "note"][0]
    assert "开个研讨室比较一下" in note["content"] and "领域专家" in note["content"]
    again = chat.open_room(con, em["id"])
    assert again["existing"] and again["room"]["id"] == rm["id"] and len(rooms.list_rooms(con, "github-ai")) == 1
    assert [x for x in chat.messages(con) if x["id"] == em["id"]][0]["meta"]["room_id"] == rm["id"]
    assert con.execute("SELECT count(*) FROM room_message").fetchone()[0] == 0        # 研讨室内容不回流群聊，反之亦然


def test_open_room_endpoint(client):
    H = {"X-Eeeyse-Token": server.TOKEN}
    assert client.post("/api/chat/messages/1/room").status_code == 403
    assert client.post("/api/chat/messages/999/room", headers=H).status_code == 404
