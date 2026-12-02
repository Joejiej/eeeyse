import json

import pytest
from fastapi.testclient import TestClient

from eeeyse.features.chat import service as chat
from eeeyse.core import config
from eeeyse.features.home import service as home
from eeeyse.data.sources.github import ingest
from eeeyse.features.profile import service as profile
from eeeyse import server
from eeeyse.llm import settings
from eeeyse.features.workspace import service as workspace
from eeeyse.llm import client as llm
from conftest import make_root, open_db
from test_ingest import repo, snap
from test_settings import SECRET, mem_keyring  # noqa: F401

ANSWERS = {
    "topic": {"text": "企业知识库 RAG 方案选型"},
    "purpose": {"choices": ["技术选型 / 决策"], "other": "内部分享"},
    "objects": {"choices": ["开源项目", "论文"]},
    "focus": {"text": "向量数据库，重排序；RAG 评估"},
    "exclude": {"text": "营销软文"},
    "sources": {"text": "https://github.com/topics/rag"},
    "frequency": {"choices": ["每周几次"]},
    "depth": {"choices": ["深入"]},
    "success": {"text": "每周确定一个值得试用的方案"},
}


def charter(mode="reuse", eid="ai-agent"):
    return {"name": "RAG 选型跟踪", "summary": "跟踪企业知识库 RAG 的开源方案与评估方法", "goal": "每周确定值得试用的方案",
            "uses": ["技术选型"], "scope_in": ["向量数据库", "重排序", "RAG 评估"], "scope_out": ["营销软文"],
            "entities": [{"name": "开源仓库", "description": "RAG 相关仓库"}, {"name": "论文", "description": "检索与评估论文"}],
            "data_needs": [{"entity": "开源仓库", "fields": ["full_name", "stars", "readme"], "frequency": "每天",
                            "notes": "用户提供：https://github.com/topics/rag"}],
            "report": {"cadence": "每周三次", "depth": "深入", "sections": ["本期重点", "方案对比", "专家点评"]},
            "success": ["每周给出 1 个值得试用的方案"],
            "expert": {"mode": mode, "expert_id": eid, "title": "RAG 工程专家", "domain": "检索增强生成",
                       "why": "AI 专家覆盖 RAG", "responsibilities": ["方案评估", "专家点评"]},
            "risks": ["论文数据源尚未确定"], "open_questions": ["是否包含闭源方案？"]}


def reply(obj):
    return {"choices": [{"message": {"content": json.dumps(obj, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 800, "completion_tokens": 600}}


@pytest.fixture
def con(tmp_root, mem_keyring):  # noqa: F811
    _, c = open_db(make_root(tmp_root))
    settings.add_custom(c, None, "gw", "https://api.example.com/v1")
    settings.set_key(c, "custom-gw", SECRET)
    settings.update_role(c, "concierge", provider_id="custom-gw", model="gpt-main")
    return c


def test_main_workspace_seeded(con):
    ws = workspace.list_all(con)
    assert [w["id"] for w in ws] == ["github-ai"] and ws[0]["status"] == "active" and ws[0]["main"]
    t = ws[0]["team"]
    assert [s["id"] for s in t["staff"]] == ["concierge", "steward", "analyst", "editor", "reviewer"]
    assert t["experts"] == [{"id": "ai-agent", "name": "AI / Agent 领域专家", "domain": "AI 模型、Agent 框架与工具链、RAG、MCP",
                             "status": "active", "owner": True}]
    assert workspace.data_module(con, "github-ai") == "github-ai"
    assert workspace.experts(con)[0]["serves"] == ["GitHub AI / Agent 项目"]


def test_intake_validation():
    out = workspace.normalize_intake(ANSWERS)
    assert out["purpose"] == ["技术选型 / 决策", "内部分享"] and out["focus"] == ["向量数据库", "重排序", "RAG 评估"]
    assert out["frequency"] == "每周几次" and out["depth"] == "深入" and out["sources"] == ["https://github.com/topics/rag"]
    with pytest.raises(workspace.WorkspaceError, match="主题"):
        workspace.normalize_intake({k: v for k, v in ANSWERS.items() if k != "topic"})
    assert workspace.normalize_intake({**ANSWERS, "exclude": {}})["exclude"] == []          # 可选题


def test_create_draft_confirm_reuse(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append((body, timeout)) or reply(charter()))
    w = workspace.create(con, ANSWERS)
    assert w["status"] == "intake" and w["title"] == "企业知识库 RAG 方案选型" and w["id"].startswith("w-")
    w = workspace.draft_charter(con, w["id"])
    assert w["status"] == "charter" and w["title"] == "RAG 选型跟踪" and w["charter"]["expert"]["expert_id"] == "ai-agent"
    body, timeout = seen[0]
    sys_msg, user_msg = body["messages"][0]["content"], body["messages"][1]["content"]
    assert timeout == 180 and "<charter_task>" in sys_msg and "<work_task>" in sys_msg and "status: intake" in sys_msg
    assert "企业知识库 RAG 方案选型" in user_msg and "id=ai-agent" in user_msg and "<existing_experts>" in user_msg
    w = workspace.confirm(con, w["id"], name="RAG 选型")
    assert w["status"] == "building" and w["title"] == "RAG 选型" and w["team"]["experts"][0]["id"] == "ai-agent"
    assert set(workspace.experts(con)[0]["serves"]) == {"GitHub AI / Agent 项目", "RAG 选型"}        # 专家被复用
    task = profile.get_layer(con, "task", w["id"])
    assert task["depth"] == "深入" and "重排序" in task["focus"] and task["goal"] == "每周确定值得试用的方案"
    with pytest.raises(workspace.WorkspaceError):
        workspace.draft_charter(con, w["id"])                     # 确认后不能重写
    block = workspace.context_block(con, w["id"])
    assert "RAG 选型" in block and "no data has been delivered" in block and "AI / Agent 领域专家" in block


def test_hire_and_bad_reuse(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply(charter("reuse", "ghost")))
    w = workspace.draft_charter(con, workspace.create(con, ANSWERS)["id"])
    assert w["charter"]["expert"]["mode"] == "hire"               # 不存在的专家 → 改为新聘
    w = workspace.confirm(con, w["id"])
    owner = w["team"]["experts"][0]
    assert w["status"] == "building" and owner["status"] == "pending_hire" and owner["name"] == "RAG 工程专家"
    assert "hiring not yet completed" in workspace.context_block(con, w["id"])


def test_user_overrides_expert_and_feedback(con, monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or reply(charter("hire", "")))
    wid = workspace.create(con, ANSWERS)["id"]
    workspace.draft_charter(con, wid)
    workspace.draft_charter(con, wid, feedback="范围收窄到开源方案")
    assert "<user_feedback>" in seen[1]["messages"][1]["content"] and "<previous_charter>" in seen[1]["messages"][1]["content"]
    with pytest.raises(workspace.WorkspaceError):
        workspace.confirm(con, wid, expert={"mode": "reuse", "expert_id": "nobody"})
    w = workspace.confirm(con, wid, expert={"mode": "reuse", "expert_id": "ai-agent"})
    assert w["status"] == "building" and w["charter"]["expert"]["title"] == "AI / Agent 领域专家"


def test_draft_failure_keeps_intake(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply({"name": "x"}))
    wid = workspace.create(con, ANSWERS)["id"]
    with pytest.raises(workspace.WorkspaceError, match="没有写成"):
        workspace.draft_charter(con, wid)
    assert workspace.get(con, wid)["status"] == "intake" and not workspace.get(con, wid)["drafting"]


def test_archive_delete_and_limits(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply(charter()))
    wid = workspace.create(con, ANSWERS)["id"]
    workspace.draft_charter(con, wid)
    chat.post_user(con, "hi", wid)
    workspace.delete_draft(con, wid)
    assert not workspace.exists(con, wid) and con.execute("SELECT count(*) FROM chat_message").fetchone()[0] == 0
    with pytest.raises(workspace.WorkspaceError):
        workspace.delete_draft(con, "github-ai")
    w = workspace.archive(con, "github-ai", True)
    assert w["status"] == "archived" and workspace.list_all(con) == [] and len(workspace.list_all(con, archived=True)) == 1
    assert workspace.archive(con, "github-ai", False)["status"] == "active"
    for _ in range(workspace.MAX_ACTIVE_DRAFTS):
        workspace.create(con, ANSWERS)
    with pytest.raises(workspace.WorkspaceError, match="草稿"):
        workspace.create(con, ANSWERS)


def test_chat_and_home_are_per_workspace(con, monkeypatch):
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: reply(charter()))
    wid = workspace.draft_charter(con, workspace.create(con, ANSWERS)["id"])["id"]
    workspace.confirm(con, wid)
    chat.post_user(con, "主线问题")
    m = chat.post_user(con, "新任务的问题", wid)["message"]
    assert [x["text"] for x in chat.messages(con, wid)] == ["新任务的问题"]
    assert [x["text"] for x in chat.messages(con)] == ["主线问题"]
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or reply(
        {"blocks": [{"type": "text", "text": "还没有数据，我们先确定评估指标。"}]}))
    r = chat.reply(con, "concierge", m["id"])
    assert r["ok"] and [x["sender"] for x in chat.messages(con, wid)] == ["user", "concierge"]
    sys_msg, user_msg = seen[0]["messages"][0]["content"], seen[0]["messages"][1]["content"]
    assert "<work_task>" in sys_msg and "RAG 选型跟踪" in sys_msg and "<data_context>" not in user_msg
    assert chat.clear(con, wid) == 2 and len(chat.messages(con)) == 1          # 只清空这个任务
    st = home.state(con, wid)
    assert st["available"] is False
    with pytest.raises(home.HomeError, match="还没有数据"):
        home.generate(con, wid)
    with pytest.raises(chat.ChatError):
        chat.post_user(con, "x", "nope")


def test_runner_injects_work_task_for_main(tmp_root, mem_keyring):  # noqa: F811
    cfg, c = open_db(make_root(tmp_root, {"2026-01-02.json": snap("2026-01-02", [repo("a/x", 10)])}))
    ingest.ingest_all(c, cfg)
    block = workspace.context_block(c, "github-ai")
    assert "GitHub AI / Agent 项目" in block and "no data has been delivered" not in block
    assert workspace.context_block(c, None) == "" and workspace.context_block(c, "nope") == ""


def test_endpoints(tmp_root, monkeypatch, mem_keyring):  # noqa: F811
    root = make_root(tmp_root)
    monkeypatch.setattr(config, "ROOT", root)
    monkeypatch.setenv("EEEYSE_DB", str(root / "data" / "t.db"))
    config.load.cache_clear()
    H = {"X-Eeeyse-Token": server.TOKEN}
    client = TestClient(server.app, base_url="http://127.0.0.1:8770")
    d = client.get("/api/workspaces").json()
    assert d["workspaces"][0]["id"] == "github-ai" and d["experts"][0]["id"] == "ai-agent" and d["archived_count"] == 0
    assert len(client.get("/api/workspaces/intake").json()["questions"]) == 9
    assert client.post("/api/workspaces", json={"answers": ANSWERS}).status_code == 403
    r = client.post("/api/workspaces", json={"answers": {}}, headers=H)
    assert r.status_code == 400 and "必答" in r.json()["detail"]
    wid = client.post("/api/workspaces", json={"answers": ANSWERS}, headers=H).json()["id"]
    r = client.post(f"/api/workspaces/{wid}/charter", json={}, headers=H)
    assert r.status_code == 400 and "模型" in r.json()["detail"]          # 主管没配模型
    assert client.get("/api/workspaces/nope").status_code == 404
    assert client.post(f"/api/workspaces/{wid}/confirm", json={}, headers=H).status_code == 400
    assert client.delete(f"/api/workspaces/{wid}", headers=H).json() == {"deleted": wid}
    for path in ("/", "/w/github-ai", "/system"):
        assert client.get(path).status_code == 200
    assert "wgrid" in client.get("/").text and "/static/ws.js" in client.get("/w/x").text
    config.load.cache_clear()
