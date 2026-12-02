"""领域热点（《领域热点-设计》）：信号 → 话题 → 每日简报。

- 信号只有三个入口：数据获取一侧按热点需求单交付（eeeyse.signals/1）、用户提交线索、1 号任务的 GitHub 日报（内部信号）。
  eeeyse 不抓网页，也不打开用户贴的链接。
- 热度、核实状态里的「有原始出处」、生命周期由确定性代码计算；聚类、话题卡、审校、专家点评交给模型。
- 分析、编辑、审校在幕后工作；用户只看到简报和专家点评。
"""
from __future__ import annotations

import hashlib
import contextlib
import json
import re
import sqlite3
from datetime import date, timedelta

from eeeyse.core import config, db, events, jobs
from eeeyse.core.outputs import wire_schema
from eeeyse.data.intake import signals as intake
from eeeyse.features.hot import schemas
from eeeyse.data.intake.signals import (  # noqa: F401 —— 交付部分在数据接入层，这里沿用原名
    BATCH_ID, BATCH_SCHEMA, KINDS, MAX_SIGNALS, REQUEST_SCHEMA, TIER_LABEL, _sig_view, check_token, insert_signal, receive,
    request, scan_inbox, signal, signals_of_day, sources, validate_batch)
from eeeyse.data.sources import dataset as _ds
from eeeyse.data.sources.github import cards
from eeeyse.features import rooms
from eeeyse.features import workspace
from eeeyse.llm import call
from datetime import datetime

MAX_TOPICS = 8
MIN_RELEVANCE = 0.3
OPEN_DAYS = 14                     # 聚类时可并入的已有话题：近 14 天出现过的
WINDOW = (1.0, 0.5, 0.25)          # 多源共振的时间衰减：当天、前一天、前两天
TIER_WEIGHT = {1: 3.0, 2: 2.0, 3: 1.0, 4: 1.5}
VERIFY = {"primary": "有原始出处", "relayed": "仅有转述", "disputed": "有争议", "corrected": "已更正"}
LIFECYCLE = {"new": "新出现", "rising": "升温", "steady": "持续", "cooling": "降温", "reversed": "反转"}

HotError = intake.SignalError

# 1 号任务的默认来源清单由来源目录提供（信息采集模块维护，《ACQUISITION_OWNERSHIP》§3）。
# 核心不导入采集包：由组装层在启动时登记提供函数（ADR-0010）。
_default_sources = None


def set_default_sources(provider) -> None:
    """provider() -> [(id, name, tier, kind, home, note, internal), ...]"""
    global _default_sources
    _default_sources = provider


def _today() -> str:
    return date.today().isoformat()


def _day(d: str, delta: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=delta)).isoformat()


def _clip(v, n: int) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _is_main(con, wid: str) -> bool:
    return workspace.data_module(con, wid) == cards.MODULE


# ---------------------------------------------------------------- 来源清单与需求单（交付部分在数据接入层）

def _ws_info(con, wid: str) -> dict:
    w = workspace.get(con, wid)
    ch = w.get("charter") or {}
    return {"name": w["title"], "summary": w.get("summary") or "", "goal": ch.get("goal", "") if isinstance(ch, dict) else ""}


def ensure(con: sqlite3.Connection, wid: str) -> None:
    """第一次用到时为任务建来源清单：1 号任务用默认清单；其他任务从空清单开始，由用户添加。"""
    if not workspace.exists(con, wid):
        raise HotError(f"没有工作任务 {wid}")
    if _is_main(con, wid) and not intake.has_sources(con, wid) and _default_sources is not None:
        intake.seed_sources(con, wid, list(_default_sources()))


def set_source(con: sqlite3.Connection, wid: str, sid: str, enabled: bool) -> list[dict]:
    out = intake.set_source(con, wid, sid, enabled)
    intake.refresh_request(con, wid, _ws_info(con, wid))
    return out


def add_source(con: sqlite3.Connection, wid: str, name: str, tier: int, kind: str, home: str = "") -> list[dict]:
    ensure(con, wid)
    out = intake.add_source(con, wid, name, tier, kind, home)
    intake.refresh_request(con, wid, _ws_info(con, wid))
    return out


def issue(con: sqlite3.Connection, wid: str) -> dict:
    """发出热点需求单（已有则直接返回，幂等）。"""
    ensure(con, wid)
    return intake.issue(con, wid, _ws_info(con, wid))


# ---------------------------------------------------------------- 线索与内部信号

def add_user_signal(con: sqlite3.Connection, wid: str, title: str, source: str, text: str, url: str = "", day: str | None = None) -> dict:
    """用户提交线索：只用用户写的内容，不打开链接。"""
    ensure(con, wid)
    title, source, text, url = _clip(title, 300), _clip(source, 80) or "用户提交", (text or "").strip()[:4000], (url or "").strip()
    if not title:
        raise HotError("线索需要一个标题")
    if url and not re.match(r"^https?://\S+$", url):
        raise HotError("链接需要是 http(s) 开头")
    key = url or "user:" + hashlib.sha1((title + text).encode()).hexdigest()[:16]
    sid = insert_signal(con, wid, key=key, url=url or None, title=title, source=source, channel=None, kind=None, published=db.now(),
                         summary=text[:2000] or None, excerpt=text or None, metrics=None, period=day or _today(), origin="user")
    if sid is None:
        raise HotError("这条线索已经提交过了")
    con.commit()
    return signal(con, sid)


def internal_signals(con: sqlite3.Connection, wid: str, day: str) -> int:
    """1 号任务：GitHub 日报增长榜前 10 作为「榜单评测」层的信号（eeeyse 内部数据，不涉及采集）。"""
    if not _is_main(con, wid):
        return 0
    if intake.source_enabled(con, wid, "github") is False:
        return 0
    try:
        ds = _ds.dataset(con, wid, day, github=True)
    except _ds.DatasetError:
        return 0
    if ds["day"] != day:                                          # 当天还没有快照：不用旧数据冒充今天
        return 0
    cfg = config.load()
    top = sorted((r for r in ds["rows"].values() if r["delta"]), key=lambda r: -r["delta"])[:10]
    n = 0
    for r in top:
        c = cards.card(cfg, r["key"]) or {}
        sid = insert_signal(con, wid, key=f"gh:{r['key']}:{day}", url=r["url"], title=r["key"], source="GitHub", channel="github",
                             kind="repo", published=None, summary=(c.get("tagline") or r["summary"] or "")[:600],
                             excerpt=None, metrics={"stars": r["metric"], "delta": r["delta"]}, period=day, origin="internal", tier=4)
        n += bool(sid)
    con.commit()
    return n


# ---------------------------------------------------------------- 模型调用

def _call(con, run, role: str, wid: str, prompt: str, system: str, output, purpose: str, max_tokens: int = 3000) -> dict:
    return call.ask(con, role, prompt, output=output, system=system, purpose=purpose, module=wid, max_tokens=max_tokens,
                    timeout=240, run=run, error=HotError, fail=f"{purpose} 没有完成").data


def _topic_brief(con, wid: str) -> str:
    w = workspace.get(con, wid)
    ch = w.get("charter") or {}
    goal = ch.get("goal", "") if isinstance(ch, dict) else ""
    return f"<task>\nName: {w['title']}\nSummary: {w.get('summary') or ''}\nGoal: {goal}\n</task>"


CLUSTER_SYSTEM = """<cluster_task>
Group today's signals (<signals>) into topics. A topic is one concrete event or claim (a paper, a release, a result, a controversy), not a broad theme. Assign each signal to an existing topic from <open_topics> when it is about the same event, otherwise give a short new topic title (Chinese, ≤30 chars, neutral wording — do not repeat hype such as "震惊" or overstate the claim). Signals about the same new event must share exactly the same new_title.
relevance: 0–1, how relevant the topic is to <task>. Output JSON only.
</cluster_task>"""
CLUSTER_SCHEMA = wire_schema(schemas.Cluster)

CARD_SYSTEM = """<topic_card_task>
Write a topic card for each topic in <topics>, using only its signals. Separate what is circulating from what actually happened: the strongest claims in headlines are often weaker in the primary source (e.g. "AI proved X" vs "AI formally verified one lemma of a human proof").
Fields per topic: topic (id), title (≤30 chars, neutral), one_line (one sentence), what_happened, why_matters, claim {stated: the claim as it circulates, actual: what the primary material shows, who, method, missing: what is not yet shown or verified}, evidence (signal ids such as "s3"). Every number must appear in the cited signals. Unknown fields: write "信号中未说明". Chinese, plain text. Output JSON only.
</topic_card_task>"""
CARD_SCHEMA = wire_schema(schemas.TopicCards)

REVIEW_SYSTEM = """<topic_review_task>
Check each topic card in <cards> against its signals. A card fails if a claim or number cannot be found in the cited signals, it cites signals that do not exist, or "actual" overstates what the signals show.
Also judge verify for each topic: "disputed" if a credible signal questions the claim, "corrected" if a signal retracts or corrects it, otherwise "ok". Output JSON only; issues in Chinese.
</topic_review_task>"""
REVIEW_SCHEMA = wire_schema(schemas.TopicReview)

EXPERT_SYSTEM = """<hot_comment_task>
You are the Domain Expert writing today's hot-topic briefing for the user. For each topic in <topics>, write three short Chinese sentences: credibility (how solid the evidence is, given its verify status and sources), meaning (what it means for the field), for_you (what it means for this user, using <user_profile> if present; say so if it is not relevant). Then a headline: one sentence summarizing the day. Stay within the cards and signals; label anything beyond them "领域知识：". Output JSON only.
</hot_comment_task>"""
EXPERT_SCHEMA = wire_schema(schemas.HotComment)


# ---------------------------------------------------------------- 聚类

def cluster(con: sqlite3.Connection, wid: str, day: str, *, run=None, chunk: int = 60) -> int:
    """把当天还没归入话题的信号分配到近 14 天的话题或新话题。返回处理的信号数。"""
    pending = con.execute("SELECT s.* FROM signal s WHERE s.workspace_id=? AND s.period=? AND NOT EXISTS "
                          "(SELECT 1 FROM topic_signal ts WHERE ts.signal_id = s.id) ORDER BY s.tier, s.id", (wid, day)).fetchall()
    done = 0
    for i in range(0, len(pending), chunk):
        part = pending[i:i + chunk]
        topics = con.execute("SELECT * FROM topic WHERE workspace_id=? AND last_day >= ? ORDER BY last_day DESC, id DESC LIMIT 80",
                             (wid, _day(day, -OPEN_DAYS))).fetchall()
        tmap = {f"T{j + 1}": t["id"] for j, t in enumerate(topics)}
        smap = {f"s{j + 1}": s for j, s in enumerate(part)}
        prompt = (_topic_brief(con, wid) + "\n\n<open_topics>\n"
                  + ("\n".join(f"{k}: {t['title']} (last seen {t['last_day']})" for k, t in zip(tmap, topics, strict=True)) or "(none)")
                  + "\n</open_topics>\n\n<signals>\n"
                  + "\n".join(f"{k} | {s['source']} | {TIER_LABEL[s['tier']]} | {_clip(s['title'], 160)} | {_clip(s['summary'], 240)}"
                              for k, s in smap.items()) + "\n</signals>")
        data = _call(con, run, "analyst", wid, prompt, CLUSTER_SYSTEM, schemas.Cluster, "hot_cluster")
        new_ids: dict[str, int] = {}
        now = db.now()
        for a in data.get("assign") or []:
            s = smap.get(str(a.get("signal") or "").strip())
            if s is None:
                continue
            rel = max(0.0, min(1.0, float(a.get("relevance") or 0)))
            tid = tmap.get(str(a.get("topic") or "").strip())
            if tid is None:
                title = _clip(a.get("new_title") or s["title"], 40)
                tid = new_ids.get(title)
                if tid is None:
                    tid = con.execute("INSERT INTO topic(workspace_id, title, first_day, last_day, relevance, verify, created_at) VALUES (?,?,?,?,?,?,?)",
                                      (wid, title, day, day, rel, "relayed", now)).lastrowid
                    new_ids[title] = tid
            cur = con.execute("SELECT relevance FROM topic WHERE id=?", (tid,)).fetchone()[0]
            con.execute("UPDATE topic SET last_day=max(last_day, ?), relevance=? WHERE id=?", (day, round(max(cur, rel), 3), tid))
            con.execute("INSERT OR IGNORE INTO topic_signal(topic_id, signal_id) VALUES (?,?)", (tid, s["id"]))
            done += 1
        con.commit()
    return done


# ---------------------------------------------------------------- 热度、核实、生命周期（确定性代码）

def heat(rows: list, day: str, relevance: float) -> tuple[float, dict]:
    """rows: 话题下的全部信号（含 period、source、tier）。返回 (热度, 明细)。"""
    best: dict[str, float] = {}
    for r in rows:
        age = (date.fromisoformat(day) - date.fromisoformat(r["period"])).days
        if 0 <= age < len(WINDOW):
            w = TIER_WEIGHT[r["tier"]] * WINDOW[age]
            k = r["source"].strip().lower()
            best[k] = max(best.get(k, 0), w)
    resonance = sum(best.values())
    today = sum(1 for r in rows if r["period"] == day)
    prev = [sum(1 for r in rows if r["period"] == _day(day, -k)) for k in (1, 2, 3)]
    growth = min(3.0, today / max(1.0, sum(prev) / 3))
    h = round(10 * resonance * (0.6 + 0.4 * growth / 3) * (0.5 + 0.5 * relevance), 1)
    return h, {"resonance": round(resonance, 2), "sources": len(best), "today": today, "growth": round(growth, 2)}


def _verify(rows: list, current: str) -> str:
    if current in ("disputed", "corrected"):
        return current
    return "primary" if any(r["tier"] == 1 for r in rows) else "relayed"


def compute(con: sqlite3.Connection, wid: str, day: str) -> list[dict]:
    """计算当天的话题热度、核实状态、生命周期，写入 topic_day，按简报顺序返回。"""
    tids = [r[0] for r in con.execute("SELECT DISTINCT ts.topic_id FROM topic_signal ts JOIN signal s ON s.id = ts.signal_id "
                                      "WHERE s.workspace_id=? AND s.period BETWEEN ? AND ?", (wid, _day(day, -2), day))]
    out = []
    for tid in tids:
        t = con.execute("SELECT * FROM topic WHERE id=?", (tid,)).fetchone()
        rows = con.execute("SELECT s.* FROM signal s JOIN topic_signal ts ON ts.signal_id = s.id WHERE ts.topic_id=? AND s.period <= ?",
                           (tid, day)).fetchall()
        h, d = heat(rows, day, t["relevance"])
        v = _verify(rows, t["verify"])
        prev = con.execute("SELECT * FROM topic_day WHERE topic_id=? AND day < ? ORDER BY day DESC LIMIT 1", (tid, day)).fetchone()
        if prev is None:
            lc = "new"
        elif v in ("disputed", "corrected") and prev["verify"] not in ("disputed", "corrected"):
            lc = "reversed"
        elif d["today"] == 0 or h < prev["heat"] * 0.8:
            lc = "cooling"
        elif h > prev["heat"] * 1.2:
            lc = "rising"
        else:
            lc = "steady"
        tier1 = len({r["source"].strip().lower() for r in rows if r["tier"] == 1})
        reason = f"{d['sources']} 个独立来源" + (f"，含 {tier1} 个一手出处" if tier1 else "，没有一手出处") + f"；今日新增 {d['today']} 条"
        con.execute("INSERT OR REPLACE INTO topic_day(topic_id, day, heat, rank, lifecycle, verify, reason, new_signals) VALUES (?,?,?,?,?,?,?,?)",
                    (tid, day, h, None, lc, v, reason, d["today"]))
        con.execute("UPDATE topic SET verify=? WHERE id=?", (v, tid))
        out.append({"topic_id": tid, "title": t["title"], "heat": h, "verify": v, "lifecycle": lc, "reason": reason,
                    "relevance": t["relevance"], **d})
    con.commit()
    return order(out)


def order(topics: list[dict]) -> list[dict]:
    """有原始出处 / 有争议 / 已更正在前，仅有转述在后；组内按热度。"""
    return sorted(topics, key=lambda x: (x["verify"] == "relayed", -x["heat"], x["topic_id"]))


# ---------------------------------------------------------------- 简报

def _lock(wid: str):
    return jobs.lock("hot:" + wid)


def generating(wid: str) -> bool:
    return jobs.busy("hot:" + wid)


def _topic_signals(con, tid: int, day: str, n: int = 12) -> list[dict]:
    return [_sig_view(r) for r in con.execute(
        "SELECT s.* FROM signal s JOIN topic_signal ts ON ts.signal_id = s.id WHERE ts.topic_id=? AND s.period <= ? "
        "ORDER BY s.tier, s.period DESC, s.id LIMIT ?", (tid, day, n))]


def build(con: sqlite3.Connection, wid: str, day: str | None = None, *, run=None) -> dict:
    """生成某天的热点简报（默认今天）：内部信号 → 聚类 → 热度 → 话题卡 → 审校 → 专家点评。"""
    ensure(con, wid)
    day = day or _today()
    lk = _lock(wid)
    if not lk.acquire(blocking=False):
        raise HotError("热点正在生成，请稍候")
    try:
        internal_signals(con, wid, day)
        cluster(con, wid, day, run=run)
        ranked = [t for t in compute(con, wid, day) if t["relevance"] >= MIN_RELEVANCE][:MAX_TOPICS]
        n_sig = con.execute("SELECT count(*), count(DISTINCT lower(source)) FROM signal WHERE workspace_id=? AND period=?", (wid, day)).fetchone()
        stats = {"signals": n_sig[0], "sources": n_sig[1]}
        if not ranked:
            content = {"day": day, "headline": "", "topics": [], "stats": stats,
                       "note": "今天还没有可报道的热点：没有收到信号，或信号与任务主题相关性太低。"}
            return _save(con, wid, day, content, {})
        for i, t in enumerate(ranked, 1):
            con.execute("UPDATE topic_day SET rank=? WHERE topic_id=? AND day=?", (i, t["topic_id"], day))
        con.commit()
        alias = {f"T{i + 1}": t for i, t in enumerate(ranked)}
        sig_alias, blocks = {}, []
        for k, t in alias.items():
            sigs = _topic_signals(con, t["topic_id"], day)
            t["signals"] = sigs
            lines = []
            for s in sigs:
                sk = f"s{len(sig_alias) + 1}"
                sig_alias[sk] = s
                ex = con.execute("SELECT excerpt FROM signal WHERE id=?", (s["id"],)).fetchone()[0]
                lines.append(f"  {sk} | {s['source']} | {s['tier_label']}{'' if s['listed'] else '（未列入清单）'} | {s['period']} | {_clip(s['title'], 200)}"
                             + (f"\n     summary: {_clip(s['summary'], 500)}" if s["summary"] else "")
                             + (f"\n     excerpt: {_clip(ex, 700)}" if ex else ""))
            blocks.append(f"{k}: {t['title']} | 核实 {VERIFY[t['verify']]} | 热度 {t['heat']} | {t['reason']}\n" + "\n".join(lines))
        ctx = _topic_brief(con, wid) + "\n\n<topics>\n" + "\n\n".join(blocks) + "\n</topics>"
        meta = {}
        cards = {}
        for c in (_call(con, run, "editor", wid, ctx, CARD_SYSTEM, schemas.TopicCards, "hot_cards", 5000).get("topics") or []):
            if str(c.get("topic")) in alias:
                c["evidence"] = [e for e in (c.get("evidence") or []) if e in sig_alias]
                cards[c["topic"]] = c
        reviews = {}
        try:
            rv = _call(con, run, "reviewer", wid, ctx + "\n\n<cards>\n" + json.dumps(list(cards.values()), ensure_ascii=False) + "\n</cards>",
                       REVIEW_SYSTEM, schemas.TopicReview, "hot_review", 2500)
            reviews = {str(v.get("topic")): v for v in rv.get("verdicts") or [] if str(v.get("topic")) in alias}
        except HotError as e:
            meta["review_error"] = str(e)
        for k, t in alias.items():                                # 审校判定争议 / 更正：改核实状态，必要时标反转
            v = (reviews.get(k) or {}).get("verify")
            if v in ("disputed", "corrected") and t["verify"] != v:
                prev = con.execute("SELECT verify FROM topic_day WHERE topic_id=? AND day < ? ORDER BY day DESC LIMIT 1",
                                   (t["topic_id"], day)).fetchone()
                t["verify"] = v
                if prev is not None and prev[0] not in ("disputed", "corrected"):
                    t["lifecycle"] = "reversed"
                con.execute("UPDATE topic SET verify=? WHERE id=?", (v, t["topic_id"]))
                con.execute("UPDATE topic_day SET verify=?, lifecycle=? WHERE topic_id=? AND day=?", (v, t["lifecycle"], t["topic_id"], day))
        con.commit()
        comments, headline = {}, ""
        try:
            ex_ctx = ctx + "\n\n<cards>\n" + json.dumps([dict(c, verify=VERIFY[alias[k]["verify"]]) for k, c in cards.items()], ensure_ascii=False) + "\n</cards>"
            ed = _call(con, run, "expert", wid, ex_ctx, EXPERT_SYSTEM, schemas.HotComment, "hot_expert", 3000)
            headline = _clip(ed.get("headline"), 200)
            comments = {str(c.get("topic")): c for c in ed.get("comments") or []}
        except HotError as e:
            meta["expert_error"] = str(e)
        topics = []
        for k, t in alias.items():
            c, r = cards.get(k), reviews.get(k)
            ok = bool(c) and (r is None or bool(r.get("ok")))
            series = [[x["day"], x["heat"]] for x in con.execute(
                "SELECT day, heat FROM topic_day WHERE topic_id=? AND day <= ? ORDER BY day DESC LIMIT 14", (t["topic_id"], day))][::-1]
            idmap = {s["id"]: sk for sk, s in sig_alias.items()}
            topics.append({
                "topic_id": t["topic_id"], "rank": len(topics) + 1, "title": (c or {}).get("title") or t["title"],
                "heat": t["heat"], "verify": t["verify"], "verify_label": VERIFY[t["verify"]], "lifecycle": t["lifecycle"],
                "lifecycle_label": LIFECYCLE[t["lifecycle"]], "reason": t["reason"], "series": series,
                "card": {kk: (c or {}).get(kk) for kk in ("one_line", "what_happened", "why_matters", "claim", "evidence")} if ok else None,
                "review": {"ok": ok, "issues": (r or {}).get("issues") or ([] if c else ["话题卡没有写成"]), "checked": r is not None},
                "comment": {kk: _clip((comments.get(k) or {}).get(kk), 300) for kk in ("credibility", "meaning", "for_you")} if comments.get(k) else None,
                "sources": [dict(s, ref=idmap.get(s["id"])) for s in t["signals"]],
            })
        content = {"day": day, "headline": headline, "topics": topics, "stats": stats}
        return _save(con, wid, day, content, meta)
    finally:
        lk.release()


def _save(con, wid: str, day: str, content: dict, meta: dict) -> dict:
    con.execute("INSERT OR REPLACE INTO hot_brief(workspace_id, day, content, meta, created_at) VALUES (?,?,?,?,?)",
                (wid, day, json.dumps(content, ensure_ascii=False), json.dumps(meta, ensure_ascii=False), db.now()))
    con.commit()
    db.event(con, "hot.brief", wid, day=day, topics=len(content["topics"]))
    con.commit()
    return brief(con, wid, day)


def brief(con: sqlite3.Connection, wid: str, day: str | None = None) -> dict | None:
    r = (con.execute("SELECT * FROM hot_brief WHERE workspace_id=? AND day=?", (wid, day)).fetchone() if day else
         con.execute("SELECT * FROM hot_brief WHERE workspace_id=? ORDER BY day DESC LIMIT 1", (wid,)).fetchone())
    if r is None:
        return None
    return dict(json.loads(r["content"]), created_at=r["created_at"], meta=json.loads(r["meta"] or "{}"))


def state(con: sqlite3.Connection, wid: str, day: str | None = None) -> dict:
    ensure(con, wid)
    today = _today()
    b = brief(con, wid, day)
    last = con.execute("SELECT max(period) FROM signal WHERE workspace_id=?", (wid,)).fetchone()[0]
    return {"brief": b, "days": [r[0] for r in con.execute("SELECT day FROM hot_brief WHERE workspace_id=? ORDER BY day DESC LIMIT 30", (wid,))],
            "today": today, "generating": generating(wid), "sources": sources(con, wid), "request": request(con, wid),
            "signals_today": con.execute("SELECT count(*) FROM signal WHERE workspace_id=? AND period=?", (wid, today)).fetchone()[0],
            "last_signal_day": last,
            "batches": [{"id": x["id"], "period": x["period"], "status": x["status"], "signals": x["signals"], "received_at": x["received_at"],
                         "errors": json.loads(x["errors"] or "[]")[:3]}
                        for x in con.execute("SELECT * FROM hot_batch WHERE workspace_id=? ORDER BY received_at DESC LIMIT 5", (wid,))],
            "is_main": _is_main(con, wid)}


DUE_HOUR = 10                       # 每天 10 点后自动生成（09:30 的 GitHub 快照之后）


def due(con: sqlite3.Connection, now=None) -> list[str]:
    """到点、今天有信号（或 1 号任务今天有快照）、还没有简报、今天也没失败过的任务。"""
    now = now or datetime.now()
    if now.hour < DUE_HOUR:
        return []
    today = now.date().isoformat()
    out = []
    for wid in intake.workspaces_with_sources(con):
        if con.execute("SELECT 1 FROM hot_brief WHERE workspace_id=? AND day=?", (wid, today)).fetchone():
            continue
        if con.execute("SELECT 1 FROM event WHERE kind='hot.brief.failed' AND subject=? AND at >= ?", (wid, today)).fetchone():
            continue
        w = con.execute("SELECT status FROM workspace WHERE id=?", (wid,)).fetchone()
        if w is None or w["status"] in ("archived", "paused", "intake", "charter"):
            continue
        has = con.execute("SELECT 1 FROM signal WHERE workspace_id=? AND period=? LIMIT 1", (wid, today)).fetchone()
        if not has and _is_main(con, wid):
            has = con.execute("SELECT 1 FROM snapshot WHERE module=? AND day=? LIMIT 1", (cards.MODULE, today)).fetchone()
        if has:
            out.append(wid)
    return out


def kick(wid: str, day: str | None = None) -> bool:
    """后台生成简报。EEEYSE_AUTOPILOT=off 时不运行。"""
    if jobs.mode() == "off" or generating(wid):
        return False

    def work(con):
        try:
            build(con, wid, day)
        except HotError as e:
            db.event(con, "hot.brief.failed", wid, error=str(e)[:300])
            con.commit()

    return jobs.submit(f"hot-{wid}", work)


def on_signals_accepted(ev: events.Event) -> None:
    """订阅「信号已入库」：后台生成当天简报。"""
    if ev.workspace_id:
        kick(ev.workspace_id, ev.data.get("period"))


def tick(con: sqlite3.Connection) -> list[str]:
    """每分钟巡检：处理文件交付的信号批次（入库后由事件触发生成）；到点补生成每天一期。"""
    scan_inbox(con)
    return [wid for wid in due(con) if kick(wid)]


# ---------------------------------------------------------------- 给群聊、研讨室用

def context_text(con: sqlite3.Connection, wid: str, n: int = 5) -> str:
    """最近一期简报的前几个话题，给群聊里的主管和领域专家做上下文。"""
    try:
        b = brief(con, wid)
    except sqlite3.OperationalError:
        return ""
    if not b or not b["topics"]:
        return ""
    lines = [f"- {t['title']} | {t['verify_label']} | {t['lifecycle_label']} | 热度 {t['heat']}"
             + (f" | {t['card']['one_line']}" if t.get("card") else "") for t in b["topics"][:n]]
    return f"<hot_topics day=\"{b['day']}\">\n" + "\n".join(lines) + "\n</hot_topics>"


def open_room(con: sqlite3.Connection, wid: str, topic_id: int, day: str | None = None) -> dict:
    """以话题为议题开研讨室：话题卡和信号作为笔记材料；GitHub 项目信号自动钉入。"""
    t = con.execute("SELECT * FROM topic WHERE id=? AND workspace_id=?", (topic_id, wid)).fetchone()
    if t is None:
        raise HotError("没有这个话题")
    b = brief(con, wid, day)
    item = next((x for x in (b or {}).get("topics", []) if x["topic_id"] == topic_id), None)
    title = (item or {}).get("title") or t["title"]
    claim = ((item or {}).get("card") or {}).get("claim") or {}
    q = f"「{claim.get('stated')}」到底成立到什么程度？" if claim.get("stated") else f"{title}：发生了什么，可信度如何，意味着什么？"
    room = rooms.create(con, wid, ("热点研讨：" + title)[:60], q[:600])
    sigs = _topic_signals(con, topic_id, day or _today(), 30)
    parts = [f"话题：{title}（核实状态：{VERIFY[t['verify']]}）"]
    if item and item.get("card"):
        c = item["card"]
        parts.append(f"一句话：{c.get('one_line')}\n发生了什么：{c.get('what_happened')}\n为什么重要：{c.get('why_matters')}")
        if claim:
            parts.append("主张拆解：\n" + "\n".join(f"- {lab}：{claim.get(k)}" for k, lab in
                                                  (("stated", "流传的说法"), ("actual", "实际是什么"), ("who", "谁"), ("method", "方法"), ("missing", "还差什么"))))
    parts.append("信号：\n" + "\n".join(f"- [{s['tier_label']}] {s['source']} · {s['period']} · {s['title']}" + (f" · {s['url']}" if s["url"] else "")
                                       + (f"\n  {_clip(s['summary'], 400)}" if s["summary"] else "") for s in sigs))
    rooms.add_text(con, room["id"], "note", "热点话题与信号", "\n\n".join(parts))
    for s in sigs:
        if s["kind"] == "repo":
            with contextlib.suppress(rooms.RoomError):
                rooms.pin_item(con, room["id"], s["title"])
    return rooms.get(con, room["id"])
