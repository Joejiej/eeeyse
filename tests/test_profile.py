
import pytest

from eeeyse.features.profile import service as profile
from eeeyse.llm import settings
from eeeyse.llm import client as llm
from eeeyse.llm import runner
from conftest import make_root, open_db
from test_settings import SECRET, mem_keyring  # noqa: F401


@pytest.fixture
def con(tmp_root, mem_keyring):  # noqa: F811
    _, c = open_db(make_root(tmp_root))
    return c


def test_save_validate_and_clear_fields(con):
    n = profile.save_layer(con, "base", None, {"role": "独立开发者", "skills": "Python，RAG, Python", "level": "中级"})
    assert n == 3 and profile.get_layer(con, "base") == {"role": "独立开发者", "skills": ["Python", "RAG"], "level": "中级"}
    assert profile.save_layer(con, "base", None, {"role": "独立开发者"}) == 0           # 没变化
    profile.save_layer(con, "base", None, {"level": None})                             # 清除
    assert "level" not in profile.get_layer(con, "base")
    with pytest.raises(profile.ProfileError):
        profile.save_layer(con, "base", None, {"level": "专家"})                        # 不在选项里
    with pytest.raises(profile.ProfileError):
        profile.save_layer(con, "base", None, {"nope": "x"})
    with pytest.raises(profile.ProfileError):
        profile.save_layer(con, "task", None, {"goal": "x"})                           # 任务画像需要模块
    with pytest.raises(profile.ProfileError):
        profile.save_layer(con, "task", "github-ai", {"watchlist": [f"a/{i}" for i in range(31)]})
    assert profile.save_layer(con, "task", "github-ai", {"watchlist": [f"a/{i}" for i in range(30)]}) == 1   # 30 项以内可以


def test_merge_override_and_render(con):
    profile.save_layer(con, "base", None, {"role": "独立开发者", "reading_depth": "概览"})
    profile.save_layer(con, "task", "github-ai", {"goal": "技术选型", "depth": "深入"})
    m = {x["key"]: x for x in profile.merged(con, "github-ai")}
    assert "reading_depth" not in m and m["depth"]["value"] == "深入" and m["depth"]["layer"] == "task"
    assert m["role"]["layer"] == "base"
    txt = profile.render(con, "github-ai")
    assert txt.startswith("<user_profile>") and "[base profile]: 独立开发者" in txt and "[task profile: github-ai]: 深入" in txt
    assert profile.render(con, "other-module").count("Preferred depth") == 1             # 其他模块用基础画像的深度
    profile.clear_all(con)
    assert profile.render(con, "github-ai") == ""


def test_proposals_cap_approve_reject_and_rollback(con):
    profile.save_layer(con, "base", None, {"reading_length": "长"})
    pid = profile.propose(con, "base", None, [{"field": "reading_length", "value": "短"}], "多次标注内容太长", "expert")
    with pytest.raises(profile.ProfileError):                                           # 7 天内只能一次
        profile.propose(con, "base", None, [{"field": "level", "value": "资深"}], "x", "expert")
    tid = profile.propose(con, "task", "github-ai", [{"field": "focus", "value": ["MCP"]}], "常追问 MCP", "concierge")
    profile.decide(con, pid, True)
    assert profile.get_layer(con, "base")["reading_length"] == "短"
    profile.decide(con, tid, False)
    assert profile.get_layer(con, "task", "github-ai") == {}
    with pytest.raises(profile.ProfileError):
        profile.decide(con, pid, True)                                                  # 已处理过
    with pytest.raises(profile.ProfileError):
        profile.propose(con, "task", "x", [{"field": "goal", "value": "a"}] * 4, "x", "expert")   # 最多 3 项
    snap = profile.snapshot(con, "github-ai")
    h = next(x for x in snap["history"] if x["source"] == f"proposal:{pid}")
    profile.rollback(con, h["id"])
    assert profile.get_layer(con, "base")["reading_length"] == "长"


def test_runner_injects_profile_only_for_relevant_roles(con, monkeypatch):
    settings.add_custom(con, None, "gw", "https://api.example.com/v1")
    settings.set_key(con, "custom-gw", SECRET)
    for r in ("editor", "steward"):
        settings.update_role(con, r, provider_id="custom-gw", model="m")
    profile.save_layer(con, "base", None, {"role": "数据科学家"})
    seen = []
    monkeypatch.setattr(llm, "post_json", lambda url, h, body, timeout=90: seen.append(body) or
                        {"choices": [{"message": {"content": "ok"}}]})
    runner.run(con, "editor", "hi", module="github-ai")
    runner.run(con, "steward", "hi", module="github-ai")
    marker = "Confirmed by the user. Task-profile fields override the base profile."
    assert marker in seen[0]["messages"][0]["content"] and "数据科学家" in seen[0]["messages"][0]["content"]
    assert marker not in seen[1]["messages"][0]["content"] and "数据科学家" not in seen[1]["messages"][0]["content"]


def test_questionnaire_template_is_valid(con):
    for layer, n in (("base", 8), ("task", 6)):
        qs = profile.questionnaire(con, layer, "github-ai")["questions"]
        assert len(qs) == n and len({q["field"] for q in qs}) == n
        for q in qs:
            assert q["field"] in profile.FIELDS[layer]
            f = profile.FIELDS[layer][q["field"]]
            if f.kind == "choice":
                assert set(q["options"]) <= set(f.choices) and not q["allow_other"]


ANSWERS = {
    "role": {"choices": ["工程师 / 开发者"], "detail": "负责客服 Agent 后端"},
    "background": {"choices": [], "other": "电商"},
    "skills": {"choices": ["Python", "Go"], "other": "Kafka，Python"},
    "level": {"choices": ["中级"]},
    "learning_goals": {"choices": ["Agent 工程化", "评估与可观测性"]},
    "reading_depth": {"choices": ["深入"]},
    "reading_length": {"choices": ["短"]},
    "avoid": {"choices": []},
}


def test_answers_to_values_each_mode():
    v = profile.answers_to_values("base", ANSWERS)
    assert v["role"] == "工程师 / 开发者：负责客服 Agent 后端"           # single_detail
    assert v["background"] == "电商"                                      # 用「其他」
    assert v["skills"] == ["Python", "Go", "Kafka"]                       # multi + 其他，去重
    assert v["level"] == "中级" and v["avoid"] is None
    t = profile.answers_to_values("task", {"goal": {"choices": ["技术选型", "跟进行业动态"], "detail": "给团队选框架"},
                                           "focus": {"choices": ["Agent 框架"]},
                                           "watchlist": {"detail": "a/b， c/d"}})
    assert t["goal"] == "技术选型、跟进行业动态：给团队选框架" and t["watchlist"] == ["a/b", "c/d"]
    assert profile.missing_required("task", t) == []
    assert "你希望这份日报主要帮你做什么？" in profile.missing_required("task", {})
    v2 = profile.answers_to_values("base", {"level": {"choices": ["大师"], "other": "x"}})      # 非法选项被忽略、不允许其他
    assert v2["level"] is None


def test_interview_preview_save_and_prefill_roundtrip(con):
    res = profile.interview(con, "base", None, ANSWERS, dry_run=True)
    assert res["missing"] == [] and res["changed"] == 0 and profile.get_layer(con, "base") == {}   # 预览不保存
    res = profile.interview(con, "base", None, ANSWERS)
    assert res["changed"] == 7 and profile.get_layer(con, "base")["skills"] == ["Python", "Go", "Kafka"]
    assert all(h["source"] == "interview" for h in profile.snapshot(con, "github-ai")["history"])
    pre = {q["id"]: q["prefill"] for q in profile.questionnaire(con, "base", None)["questions"]}
    assert pre["role"] == {"choices": ["工程师 / 开发者"], "other": "", "detail": "负责客服 Agent 后端"}
    assert pre["skills"] == {"choices": ["Python", "Go"], "other": "Kafka", "detail": ""}
    assert pre["background"]["other"] == "电商"
    assert profile.questionnaire(con, "task", "github-ai")["base_ready"] is True
    incomplete = profile.interview(con, "base", None, {"role": {"choices": []}}, dry_run=True)
    assert "你目前的主要角色是？" in incomplete["missing"]


def test_tags_grouping_and_override(con):
    assert profile.tags(con, "github-ai")["count"] == 0
    profile.interview(con, "base", None, ANSWERS)
    profile.save_layer(con, "task", "github-ai", {"goal": "技术选型、跟进行业动态：给团队选框架", "depth": "概览",
                                                 "focus": ["MCP / 工具调用"], "watchlist": ["a/b"], "exclude": ["课程 / 清单类"]})
    t = profile.tags(con, "github-ai")
    g = {x["group"]: [y["text"] for y in x["tags"]] for x in t["groups"]}
    assert g["identity"] == ["工程师 / 开发者", "电商", "AI 中级"]                 # 角色只显示主类，详情放在 title
    assert g["skills"] == ["Python", "Go", "Kafka"] and g["goals"] == ["Agent 工程化", "评估与可观测性"]
    assert g["prefs"] == ["长度 · 短", "深度 · 概览"]                              # 任务深度覆盖基础深度
    depth = next(y for x in t["groups"] for y in x["tags"] if y["field"] == "depth")
    assert depth["layer"] == "task" and "本模块" in depth["title"]
    assert g["task"] == ["技术选型", "跟进行业动态", "MCP / 工具调用", "不关注 · 课程 / 清单类", "★ a/b"]
    role = next(y for x in t["groups"] for y in x["tags"] if y["field"] == "role")
    assert role["title"] == "工程师 / 开发者：负责客服 Agent 后端"
    assert t["base_ready"] and t["task_ready"] and t["count"] == sum(len(v) for v in g.values())
    assert "avoid" not in g                                                         # 「不看」为空时不出现
