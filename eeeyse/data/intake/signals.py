"""信号交付（L2，《领域热点-设计》§3.4）：来源清单、热点需求单、`eeeyse.signals/1` 批次的校验与入库。

- 只描述要什么、校验交来的是什么；不规定也不实现怎么获取（ADR-0010）。
- 入库通过后发出「信号已入库」事件，领域热点订阅后生成简报。
- 话题、热度、核实、简报在领域热点（features/hot）。
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from datetime import date

from eeeyse.core import db, events
from eeeyse.data.intake import protocol

REQUEST_SCHEMA = "eeeyse.signal_request/1"
BATCH_SCHEMA = "eeeyse.signals/1"
MAX_SIGNALS = 2000
TIER_LABEL = {1: "一手出处", 2: "专业媒体", 3: "社区讨论", 4: "榜单评测"}
KINDS = ["paper", "official", "media", "community", "leaderboard", "repo"]
BATCH_ID = re.compile(protocol.BATCH_ID_PATTERN)


class SignalError(ValueError):
    pass


def _clip(v, n: int) -> str:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


# ---------------------------------------------------------------- 来源清单

def seed_sources(con: sqlite3.Connection, wid: str, rows: list[tuple]) -> None:
    """第一次为任务建来源清单（已有则不动）。rows：(id, name, tier, kind, home, note, internal)。"""
    if con.execute("SELECT 1 FROM hot_source WHERE workspace_id=? LIMIT 1", (wid,)).fetchone() or not rows:
        return
    con.executemany("INSERT INTO hot_source(workspace_id, id, name, tier, kind, home, note, internal) VALUES (?,?,?,?,?,?,?,?)",
                    [(wid,) + tuple(s) for s in rows])
    con.commit()


def has_sources(con: sqlite3.Connection, wid: str) -> bool:
    return con.execute("SELECT 1 FROM hot_source WHERE workspace_id=? LIMIT 1", (wid,)).fetchone() is not None


def source_enabled(con: sqlite3.Connection, wid: str, sid: str) -> bool | None:
    r = con.execute("SELECT enabled FROM hot_source WHERE workspace_id=? AND id=?", (wid, sid)).fetchone()
    return None if r is None else bool(r["enabled"])


def workspaces_with_sources(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in con.execute("SELECT DISTINCT workspace_id FROM hot_source")]


def sources(con: sqlite3.Connection, wid: str) -> list[dict]:
    return [{"id": r["id"], "name": r["name"], "tier": r["tier"], "tier_label": TIER_LABEL[r["tier"]], "kind": r["kind"],
             "home": r["home"], "note": r["note"], "enabled": bool(r["enabled"]), "internal": bool(r["internal"])}
            for r in con.execute("SELECT * FROM hot_source WHERE workspace_id=? ORDER BY tier, rowid", (wid,))]


def set_source(con: sqlite3.Connection, wid: str, sid: str, enabled: bool) -> list[dict]:
    if con.execute("UPDATE hot_source SET enabled=? WHERE workspace_id=? AND id=?", (int(enabled), wid, sid)).rowcount == 0:
        raise SignalError(f"没有来源 {sid}")
    con.commit()
    return sources(con, wid)


def add_source(con: sqlite3.Connection, wid: str, name: str, tier: int, kind: str, home: str = "") -> list[dict]:
    name = _clip(name, 80)
    if not name:
        raise SignalError("来源名称不能为空")
    if tier not in TIER_LABEL or kind not in KINDS:
        raise SignalError("层级只能是 1–4，类型只能是 " + " / ".join(KINDS))
    if home and not re.match(r"^https?://", home):
        raise SignalError("主页需要是 http(s) 链接")
    sid = "u-" + hashlib.sha1(name.encode()).hexdigest()[:8]
    con.execute("INSERT OR REPLACE INTO hot_source(workspace_id, id, name, tier, kind, home, note, enabled, internal) VALUES (?,?,?,?,?,?,?,1,0)",
                (wid, sid, name, tier, kind, home or None, "用户添加"))
    con.commit()
    return sources(con, wid)


def _tier_of(con, wid: str, channel: str | None, source: str) -> tuple[int, bool, str | None]:
    """(层级, 是否在清单里, 规范化的来源编号)。不在清单里的按社区讨论层计权。"""
    rows = con.execute("SELECT id, name, tier FROM hot_source WHERE workspace_id=? AND enabled=1", (wid,)).fetchall()
    for r in rows:
        if channel and channel == r["id"]:
            return r["tier"], True, r["id"]
    s = (source or "").lower()
    for r in rows:                                              # 没给 channel 时按发布方名称匹配（如「Anthropic」）
        head = r["name"].split("（")[0].lower()
        if s and (s == head or s == r["id"]):
            return r["tier"], True, r["id"]
    return 3, False, None


# ---------------------------------------------------------------- 热点需求单（只描述要什么，不规定怎么取）

def _spec(con, wid: str, rid: str, ws: dict) -> dict:
    """ws：{name, summary, goal}，由领域热点从工作任务取来。"""
    _, inbox = protocol.dirs()
    base = protocol.base_url()
    srcs = [s for s in sources(con, wid) if s["enabled"] and not s["internal"]]
    return {
        "schema": REQUEST_SCHEMA, "request_id": rid, "issued_at": db.now(),
        "workspace": {"id": wid, "name": ws.get("name", ""), "summary": ws.get("summary", "")},
        "topic": {"goal": ws.get("goal", ""), "what": "该领域每天被讨论的热点：论文、发布、研究结论、争议与更正"},
        "sources": [{"channel": s["id"], "name": s["name"], "tier": s["tier"], "tier_label": s["tier_label"], "kind": s["kind"],
                     "home": s["home"], "note": s["note"]} for s in srcs],
        "notes": ["来源清单是提示：能否获取、怎么获取由数据获取一侧决定，并遵守各来源的使用条款",
                  "每天交付前一天到当天发布的信号；同一链接重复交付会被去重",
                  "summary 与 excerpt 请保留原文措辞，不要改写；数字以原文为准"],
        "cadence": {"freq": "daily", "at": "09:00"},
        "delivery": {
            "batch_format": {"schema": BATCH_SCHEMA, "request_id": rid, "batch_id": "唯一字符串（4–80 位字母数字与 _.:-），重复交付视为重放",
                             "period": "YYYY-MM-DD，信号所属日期", "produced_at": "ISO 时间",
                             "signals": [{"url": "http(s) 链接（必填）", "title": "标题（必填）", "source": "发布方名称（必填）",
                                          "channel": "来源清单里的 channel（选填）", "kind": " / ".join(KINDS) + "（选填）",
                                          "published": "ISO 时间（选填）", "summary": "摘要，≤2000 字（选填）",
                                          "excerpt": "正文摘录，≤4 KB（选填）", "metrics": {"comments": 0, "points": 0}}]},
            "push": {"method": "POST", "url": f"{base}/api/hot/inbox/{rid}", "header": "X-Eeeyse-Request-Token"},
            "file": {"dir": str(inbox / rid) + "/<batch_id>/",
                     "files": ["manifest.json（批次除 signals 外的字段）", "signals.jsonl（每行一个信号）", "_READY（写完最后放）"]},
        },
    }


def _req_view(r) -> dict:
    outbox, _ = protocol.dirs()
    spec = json.loads(r["spec"])
    return {"id": r["id"], "status": r["status"], "issued_at": r["issued_at"], "updated_at": r["updated_at"],
            "sources": len(spec.get("sources", [])), "outbox_file": str(outbox / f"{r['id']}.json")}


def request(con: sqlite3.Connection, wid: str) -> dict | None:
    r = con.execute("SELECT * FROM hot_request WHERE workspace_id=? AND status != 'cancelled' ORDER BY issued_at DESC LIMIT 1", (wid,)).fetchone()
    return _req_view(r) if r else None


def issue(con: sqlite3.Connection, wid: str, ws: dict) -> dict:
    """发出热点需求单（已有则直接返回，幂等）。"""
    cur = request(con, wid)
    if cur:
        return cur
    rid = "hreq-" + secrets.token_hex(4)
    token = protocol.new_token()
    spec = _spec(con, wid, rid, ws)
    protocol.write_outbox(rid, spec, token)
    now = db.now()
    con.execute("INSERT INTO hot_request(id, workspace_id, spec, token_hash, status, issued_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (rid, wid, json.dumps(spec, ensure_ascii=False), protocol.hash_token(token), "issued", now, now))
    con.commit()
    db.event(con, "hot.request", wid, request=rid)
    con.commit()
    return request(con, wid)


def refresh_request(con, wid: str, ws: dict) -> None:
    """来源清单变了：重写需求单文件（换新令牌，旧令牌作废）。"""
    cur = request(con, wid)
    if not cur:
        return
    token = protocol.new_token()
    spec = _spec(con, wid, cur["id"], ws)
    protocol.write_outbox(cur["id"], spec, token)
    con.execute("UPDATE hot_request SET spec=?, token_hash=?, updated_at=? WHERE id=?",
                (json.dumps(spec, ensure_ascii=False), protocol.hash_token(token), db.now(), cur["id"]))
    con.commit()


def check_token(con: sqlite3.Connection, rid: str, token: str | None) -> dict:
    r = con.execute("SELECT * FROM hot_request WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise SignalError(f"没有热点需求单 {rid}")
    if not protocol.token_ok(token, r["token_hash"]):
        raise PermissionError("需求单令牌缺失或错误")
    if r["status"] == "cancelled":
        raise SignalError("这张需求单已作废")
    return {"id": r["id"], "workspace_id": r["workspace_id"], "status": r["status"]}


# ---------------------------------------------------------------- 信号入库

def validate_batch(batch) -> list[str]:
    errs = []
    if not isinstance(batch, dict):
        return ["批次必须是 JSON 对象"]
    if batch.get("schema") != BATCH_SCHEMA:
        errs.append(f"schema 应为 {BATCH_SCHEMA}")
    if not BATCH_ID.match(str(batch.get("batch_id") or "")):
        errs.append("batch_id 缺失或格式不对（4–80 位字母数字与 _.:-）")
    try:
        date.fromisoformat(str(batch.get("period") or ""))
    except ValueError:
        errs.append("period 应为 YYYY-MM-DD")
    sig = batch.get("signals")
    if not isinstance(sig, list) or not sig:
        return errs + ["signals 应为非空数组"]
    if len(sig) > MAX_SIGNALS:
        errs.append(f"一批最多 {MAX_SIGNALS} 个信号")
    seen = set()
    for i, s in enumerate(sig[:MAX_SIGNALS]):
        p = f"第 {i + 1} 个信号："
        if not isinstance(s, dict):
            errs.append(p + "应为对象")
            continue
        u = s.get("url")
        if not isinstance(u, str) or not re.match(r"^https?://\S+$", u) or len(u) > 1000:
            errs.append(p + "url 应为 http(s) 链接")
        elif u in seen:
            errs.append(p + "url 在批次内重复")
        else:
            seen.add(u)
        for f in ("title", "source"):
            if not isinstance(s.get(f), str) or not s[f].strip():
                errs.append(p + f"{f} 必填")
        if s.get("kind") is not None and s.get("kind") not in KINDS:
            errs.append(p + "kind 只能是 " + " / ".join(KINDS))
        for f in ("summary", "excerpt", "published", "channel"):
            if s.get(f) is not None and not isinstance(s.get(f), str):
                errs.append(p + f"{f} 应为字符串")
        if s.get("metrics") is not None and not (isinstance(s["metrics"], dict) and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in s["metrics"].values())):
            errs.append(p + "metrics 应为 {名称: 数值}")
        if len(errs) > 30:
            errs.append("错误太多，只列前 30 条")
            break
    return errs


def insert_signal(con, wid: str, *, key: str, url: str | None, title: str, source: str, channel: str | None, kind: str | None,
                   published: str | None, summary: str | None, excerpt: str | None, metrics: dict | None, period: str,
                   origin: str, batch_id: str | None = None, tier: int | None = None,
                   evidence_id: str | None = None, evidence_sha256: str | None = None) -> int | None:
    if con.execute("SELECT 1 FROM signal WHERE workspace_id=? AND key=?", (wid, key)).fetchone():
        return None
    t, listed, ch = _tier_of(con, wid, channel, source)
    if tier is not None:
        t, listed, ch = tier, True, channel
    ex = excerpt or None
    if ex and len(ex.encode("utf-8")) > 4096:
        ex = ex.encode("utf-8")[:4096].decode("utf-8", errors="ignore")
    return con.execute("INSERT INTO signal(workspace_id, key, url, title, source, channel, tier, listed, kind, published, summary, excerpt, "
                       "metrics, period, origin, batch_id, evidence_id, evidence_sha256, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (wid, key, url, _clip(title, 300), _clip(source, 80), ch, t, int(listed), kind, published,
                        (summary or "")[:2000] or None, ex, json.dumps(metrics, ensure_ascii=False) if metrics else None,
                        period, origin, batch_id, evidence_id, evidence_sha256, db.now())).lastrowid


def receive(con: sqlite3.Connection, req: dict, batch, via: str) -> dict:
    """校验并入库一个信号批次；batch_id 重复视为重放（幂等）；任一信号不合格整批拒收。"""
    bid = str(batch.get("batch_id") or "") if isinstance(batch, dict) else ""
    old = con.execute("SELECT * FROM hot_batch WHERE id=?", (bid,)).fetchone() if bid else None
    if old:
        return {"batch_id": bid, "status": old["status"], "signals": old["signals"], "replay": True,
                "errors": json.loads(old["errors"] or "[]")}
    wid = req["workspace_id"]
    errs = validate_batch(batch)
    now = db.now()
    period = str(batch.get("period") or "?") if isinstance(batch, dict) else "?"
    if errs:
        if BATCH_ID.match(bid):
            con.execute("INSERT INTO hot_batch(id, request_id, workspace_id, period, received_at, via, status, signals, errors) VALUES (?,?,?,?,?,?,?,?,?)",
                        (bid, req["id"], wid, period, now, via, "rejected", 0, json.dumps(errs, ensure_ascii=False)))
            con.commit()
        db.event(con, "hot.batch.rejected", wid, batch=bid)
        con.commit()
        return {"batch_id": bid, "status": "rejected", "signals": 0, "errors": errs}
    added = dup = 0
    for s in batch["signals"]:
        sid = insert_signal(con, wid, key=s["url"], url=s["url"], title=s["title"], source=s["source"], channel=s.get("channel"),
                             kind=s.get("kind"), published=s.get("published"), summary=s.get("summary"), excerpt=s.get("excerpt"),
                             metrics=s.get("metrics"), period=period, origin="delivery", batch_id=bid,
                             evidence_id=s.get("evidence_id"), evidence_sha256=s.get("evidence_sha256"))
        added, dup = (added + 1, dup) if sid else (added, dup + 1)
    con.execute("INSERT INTO hot_batch(id, request_id, workspace_id, period, received_at, via, status, signals, errors) VALUES (?,?,?,?,?,?,?,?,?)",
                (bid, req["id"], wid, period, now, via, "accepted", added, "[]"))
    con.execute("UPDATE hot_request SET status='delivering', updated_at=? WHERE id=?", (now, req["id"]))
    con.commit()
    db.event(con, "hot.batch.accepted", wid, batch=bid, signals=added)
    con.commit()
    if added:
        events.publish(events.SIGNALS_ACCEPTED, wid, con=con, period=period, signals=added, batch=bid)
    return {"batch_id": bid, "status": "accepted", "signals": added, "duplicates": dup, "period": period, "errors": []}


def scan_inbox(con: sqlite3.Connection) -> list[dict]:
    """处理 data/inbox/hreq-*/<batch_id>/ 下带 _READY、还没有 _RESULT.json 的批次目录。"""
    done = []
    for rdir in protocol.request_dirs("hreq-"):
        r = con.execute("SELECT * FROM hot_request WHERE id=? AND status != 'cancelled'", (rdir.name,)).fetchone()
        if r is None:
            continue
        req = {"id": r["id"], "workspace_id": r["workspace_id"]}
        for bdir in protocol.ready_batches(rdir):
            try:
                res = receive(con, req, protocol.read_batch(bdir, "signals", "signals.jsonl"), "file")
            except (OSError, ValueError) as e:
                res = {"batch_id": bdir.name, "status": "rejected", "signals": 0, "errors": [f"读取批次文件失败：{e}"[:300]]}
            protocol.write_result(bdir, res)
            done.append(dict(res, workspace_id=r["workspace_id"]))
    return done


def _sig_view(r) -> dict:
    return {"id": r["id"], "title": r["title"], "url": r["url"], "source": r["source"], "channel": r["channel"], "tier": r["tier"],
            "tier_label": TIER_LABEL[r["tier"]], "listed": bool(r["listed"]), "kind": r["kind"], "published": r["published"],
            "summary": r["summary"] or "", "period": r["period"], "origin": r["origin"],
            "metrics": json.loads(r["metrics"]) if r["metrics"] else {},
            "evidence_id": r["evidence_id"], "evidence_sha256": r["evidence_sha256"]}


def signal(con, sid: int) -> dict:
    return _sig_view(con.execute("SELECT * FROM signal WHERE id=?", (sid,)).fetchone())


def signals_of_day(con, wid: str, day: str) -> list[dict]:
    return [_sig_view(r) for r in con.execute("SELECT * FROM signal WHERE workspace_id=? AND period=? ORDER BY tier, id", (wid, day))]
