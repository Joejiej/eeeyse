"""需求单与数据交付（《工作任务自动构建-设计》§3.5、§3.6）。

- 需求单（eeeyse.data_request/1）只描述需要什么数据；不规定数据从哪里来、怎么取（采集由数据获取一侧负责）。
- 交付两种方式，批次格式相同（eeeyse.batch/1）：
  推送 POST /api/inbox/<request_id>（X-Eeeyse-Request-Token），
  文件 data/inbox/<request_id>/<batch_id>/manifest.json + items.jsonl + _READY。
- 校验是确定性的代码：格式、条目、数量、大小；任一不通过整批拒收并记录原因。batch_id 重复视为重放，幂等。
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from datetime import date, datetime

from eeeyse.core import db, events
from eeeyse.data.intake import protocol
from eeeyse.data.sources import items as modules   # 模块定义的读取（current / by_id）

REQUEST_SCHEMA = "eeeyse.data_request/1"
BATCH_SCHEMA = "eeeyse.batch/1"
MAX_ITEMS = 5000
BATCH_ID = re.compile(protocol.BATCH_ID_PATTERN)
STATUSES = ["issued", "accepted", "unable", "delivering", "cancelled"]
REPORTABLE = ["accepted", "unable", "delivering"]


class RequestError(ValueError):
    pass


_dirs, _hash, port = protocol.dirs, protocol.hash_token, protocol.port      # 交付协议的公共部分


# ---------------------------------------------------------------- 需求单

def build_spec(con: sqlite3.Connection, wid: str, mod: dict, rid: str) -> dict:
    w = con.execute("SELECT title, summary, intake, charter FROM workspace WHERE id=?", (wid,)).fetchone()
    ch = json.loads(w["charter"] or "{}")
    intake = json.loads(w["intake"] or "{}")
    s = mod["spec"]
    _, inbox = _dirs()
    base = f"http://127.0.0.1:{port()}"
    return {
        "schema": REQUEST_SCHEMA, "request_id": rid, "issued_at": db.now(),
        "workspace": {"id": wid, "name": w["title"], "summary": w["summary"]},
        "module": {"id": mod["id"], "kind": s["kind"], "version": mod["version"]},
        "topic": {"goal": ch.get("goal", ""), "scope_in": ch.get("scope_in", []), "scope_out": ch.get("scope_out", [])},
        "entity": s["entity"], "fields": s["fields"], "metrics": s["metrics"], "attachments": s["attachments"],
        "cadence": s["cadence"], "checks": s["checks"],
        "hints": {"user_sources": intake.get("sources") or [],
                  "notes": [d.get("notes") for d in ch.get("data_needs", []) if d.get("notes")]},
        "delivery": {
            "batch_schema": BATCH_SCHEMA,
            "batch_format": {"schema": BATCH_SCHEMA, "request_id": rid, "batch_id": "唯一字符串，重复交付视为重放",
                             "period": "YYYY-MM-DD，数据所属日期", "produced_at": "ISO 时间",
                             "items": [{"fields": {"<字段名>": "<值>"}, "metrics": {"<指标名>": 0},
                                        "attachments": {"<附件名>": "长文本"}}]},
            "push": {"method": "POST", "url": f"{base}/api/inbox/{rid}", "header": "X-Eeeyse-Request-Token"},
            "file": {"dir": str(inbox / rid) + "/<batch_id>/",
                     "files": ["manifest.json（批次除 items 外的字段）", "items.jsonl（每行一个条目）", "_READY（写完最后放）"]},
            "status": {"method": "POST", "url": f"{base}/api/requests/{rid}/status", "header": "X-Eeeyse-Request-Token",
                       "body": {"status": "accepted / unable / delivering", "note": "说明"}},
        },
    }


def issue(con: sqlite3.Connection, wid: str) -> dict:
    """为任务当前的模块定义发出需求单（已有有效需求单则直接返回，幂等）。"""
    mod = modules.current(con, wid)
    if mod is None:
        raise RequestError("任务还没有有效的模块定义")
    r = con.execute("SELECT id FROM data_request WHERE workspace_id=? AND module_id=? AND status != 'cancelled'",
                    (wid, mod["id"])).fetchone()
    if r:
        return get(con, r["id"])
    con.execute("UPDATE data_request SET status='cancelled', updated_at=? WHERE workspace_id=? AND status != 'cancelled'",
                (db.now(), wid))
    rid = "req-" + secrets.token_hex(4)
    token = protocol.new_token()
    spec = build_spec(con, wid, mod, rid)
    protocol.write_outbox(rid, spec, token)                                    # 文件里有令牌：只有本机用户可读
    now = db.now()
    con.execute("INSERT INTO data_request(id, workspace_id, module_id, spec, token_hash, status, issued_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (rid, wid, mod["id"], json.dumps(spec, ensure_ascii=False), _hash(token),
                                              "issued", now, now))
    con.commit()
    db.event(con, "request.issued", wid, request=rid, module=mod["id"])
    return get(con, rid)


def _view(r: sqlite3.Row) -> dict:
    outbox, _ = _dirs()
    return {"id": r["id"], "workspace_id": r["workspace_id"], "module_id": r["module_id"], "status": r["status"],
            "note": r["note"], "issued_at": r["issued_at"], "updated_at": r["updated_at"], "spec": json.loads(r["spec"]),
            "outbox_file": str(outbox / f"{r['id']}.json")}


def get(con: sqlite3.Connection, rid: str) -> dict:
    r = con.execute("SELECT * FROM data_request WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise RequestError(f"没有需求单 {rid}")
    return _view(r)


def list_open(con: sqlite3.Connection) -> list[dict]:
    return [_view(r) for r in con.execute("SELECT * FROM data_request WHERE status != 'cancelled' ORDER BY issued_at")]


def for_workspace(con: sqlite3.Connection, wid: str) -> dict | None:
    r = con.execute("SELECT * FROM data_request WHERE workspace_id=? AND status != 'cancelled' ORDER BY issued_at DESC LIMIT 1",
                    (wid,)).fetchone()
    return _view(r) if r else None


def check_token(con: sqlite3.Connection, rid: str, token: str | None) -> dict:
    r = con.execute("SELECT * FROM data_request WHERE id=?", (rid,)).fetchone()
    if r is None:
        raise RequestError(f"没有需求单 {rid}")
    if not protocol.token_ok(token, r["token_hash"]):
        raise PermissionError("需求单令牌缺失或错误")
    if r["status"] == "cancelled":
        raise RequestError("这张需求单已作废")
    return _view(r)


def report_status(con: sqlite3.Connection, rid: str, status: str, note: str = "") -> dict:
    if status not in REPORTABLE:
        raise RequestError("status 只能是 " + " / ".join(REPORTABLE))
    con.execute("UPDATE data_request SET status=?, note=?, updated_at=? WHERE id=?", (status, (note or "")[:500], db.now(), rid))
    con.commit()
    db.event(con, "request.status", None, request=rid, status=status)
    return get(con, rid)


# ---------------------------------------------------------------- 批次校验

def _is_type(v, t: str) -> bool:
    if t in ("string", "text"):
        return isinstance(v, str)
    if t == "int":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "float":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "url":
        return isinstance(v, str) and bool(re.match(r"^https?://[^\s]+$", v))
    if t == "datetime":
        if not isinstance(v, str):
            return False
        try:
            datetime.fromisoformat(v.replace("Z", "+00:00"))
            return True
        except ValueError:
            return False
    if t == "string[]":
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    return False


def validate_batch(con: sqlite3.Connection, req: dict, batch: dict) -> tuple[list[str], list[str]]:
    """返回 (错误, 警告)。有错误整批拒收。"""
    errs, warns = [], []
    if not isinstance(batch, dict):
        return ["批次应为 JSON 对象"], warns
    if batch.get("schema") != BATCH_SCHEMA:
        errs.append(f"schema 应为 {BATCH_SCHEMA}")
    if batch.get("request_id") != req["id"]:
        errs.append("request_id 与需求单不一致")
    if not BATCH_ID.match(str(batch.get("batch_id") or "")):
        errs.append("batch_id 缺失或格式不对（4–80 位字母数字与 _.:-）")
    try:
        date.fromisoformat(str(batch.get("period")))
    except ValueError:
        errs.append("period 应为 YYYY-MM-DD")
    items = batch.get("items")
    if not isinstance(items, list):
        return errs + ["items 应为数组"], warns
    if len(items) > MAX_ITEMS:
        return errs + [f"条目超过上限 {MAX_ITEMS}"], warns
    mod = modules.by_id(con, req["module_id"])
    s = mod["spec"]
    fields = {f["name"]: f for f in s["fields"]}
    metrics = {m["name"] for m in s["metrics"]}
    atts = {a["name"]: a for a in s["attachments"]}
    key = s["entity"]["key"]
    seen: set = set()
    for i, it in enumerate(items):
        if len(errs) >= 20:
            errs.append("错误过多，只列前 20 条")
            break
        p = f"items[{i}]"
        if not isinstance(it, dict) or not isinstance(it.get("fields"), dict):
            errs.append(f"{p} 应为对象且含 fields")
            continue
        fv = it["fields"]
        for name, f in fields.items():
            v = fv.get(name)
            if v is None or v == "":
                if f["required"]:
                    errs.append(f"{p}.fields.{name} 必填")
            elif not _is_type(v, f["type"]):
                errs.append(f"{p}.fields.{name} 应为 {f['type']}")
        extra = set(fv) - set(fields)
        if extra:
            warns.append(f"{p} 有未声明的字段（已忽略）：{'、'.join(sorted(extra))[:80]}")
        k = fv.get(key)
        if k in seen:
            errs.append(f"{p} 主键 {key} = {str(k)[:60]} 在批内重复")
        seen.add(k)
        for m, v in (it.get("metrics") or {}).items():
            if m not in metrics:
                warns.append(f"{p}.metrics.{m} 未声明（已忽略）")
            elif not _is_type(v, "float"):
                errs.append(f"{p}.metrics.{m} 应为数值")
        for a, v in (it.get("attachments") or {}).items():
            if a not in atts:
                warns.append(f"{p}.attachments.{a} 未声明（已忽略）")
            elif not isinstance(v, str):
                errs.append(f"{p}.attachments.{a} 应为文本")
        if s["kind"] == "ranked":
            for m in s["metrics"][:1]:
                v = (it.get("metrics") or {}).get(m["name"], fv.get(m["name"]))
                if v is None:
                    errs.append(f"{p} 缺少主指标 {m['name']}")
    ck = s["checks"]
    if len(items) < ck["min_items"]:
        errs.append(f"条目数 {len(items)} 少于下限 {ck['min_items']}")
    prev = con.execute("SELECT items FROM batch WHERE module_id=? AND status='accepted' ORDER BY period DESC, received_at DESC LIMIT 1",
                       (req["module_id"],)).fetchone()
    if prev and prev["items"] and len(items) < prev["items"] * (1 - ck["max_drop_pct"] / 100):
        errs.append(f"条目数 {len(items)} 比上一批 {prev['items']} 下降超过 {ck['max_drop_pct']}%")
    return errs, warns[:20]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def receive(con: sqlite3.Connection, req: dict, batch: dict, via: str) -> dict:
    """校验并入库一个批次。重复的 batch_id 直接返回上次的结果（幂等）。"""
    bid = str((batch or {}).get("batch_id") or "") if isinstance(batch, dict) else ""
    old = con.execute("SELECT * FROM batch WHERE id=?", (bid,)).fetchone() if bid else None
    if old:
        return {"batch_id": bid, "status": old["status"], "items": old["items"], "replay": True,
                "errors": json.loads(old["errors"] or "{}").get("errors", [])}
    errs, warns = validate_batch(con, req, batch)
    now = db.now()
    period = str(batch.get("period") or "") if isinstance(batch, dict) else ""
    if errs:
        if bid and BATCH_ID.match(bid):
            con.execute("INSERT INTO batch(id, request_id, module_id, period, received_at, via, status, items, errors) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (bid, req["id"], req["module_id"], period or "?", now, via, "rejected",
                                                       len(batch.get("items") or []) if isinstance(batch.get("items"), list) else 0,
                                                       json.dumps({"errors": errs, "warnings": warns}, ensure_ascii=False)))
            con.commit()
        db.event(con, "batch.rejected", req["workspace_id"], batch=bid, errors=errs[:3])
        return {"batch_id": bid, "status": "rejected", "items": 0, "errors": errs, "warnings": warns}
    s = modules.by_id(con, req["module_id"])["spec"]
    e = s["entity"]
    atts = {a["name"]: a for a in s["attachments"]}
    declared = {f["name"] for f in s["fields"]}
    metrics = [m["name"] for m in s["metrics"]]
    truncated = 0
    for it in batch["items"]:
        fv = {k: v for k, v in it["fields"].items() if k in declared}
        key = str(fv[e["key"]])
        row = con.execute("SELECT id FROM item WHERE module_id=? AND key=?", (req["module_id"], key)).fetchone()
        vals = (str(fv.get(e["title"]) or key)[:300], fv.get(e["url"]), (str(fv.get(e["summary"]) or "")[:2000] or None) if e["summary"] else None,
                fv.get(e["time"]) if e["time"] else None, json.dumps(fv, ensure_ascii=False))
        if row:
            iid = row["id"]
            con.execute("UPDATE item SET title=?, url=?, summary=?, time=?, fields=?, last_seen=max(last_seen, ?) WHERE id=?",
                        vals + (period, iid))
        else:
            iid = con.execute("INSERT INTO item(module_id, key, title, url, summary, time, fields, first_seen, last_seen) "
                              "VALUES (?,?,?,?,?,?,?,?,?)", (req["module_id"], key) + vals + (period, period)).lastrowid
        mv = dict(it.get("metrics") or {})
        for m in metrics:                                          # 指标可以放在 metrics，也可以就是字段
            if m not in mv and isinstance(fv.get(m), (int, float)) and not isinstance(fv.get(m), bool):
                mv[m] = fv[m]
        for m, v in mv.items():
            if m in metrics:
                con.execute("INSERT OR REPLACE INTO item_metric(item_id, period, metric, value) VALUES (?,?,?,?)", (iid, period, m, float(v)))
        for a, text in (it.get("attachments") or {}).items():
            if a not in atts:
                continue
            limit = atts[a]["max_kb"] * 1024
            raw = text.encode("utf-8")
            cut = len(raw) > limit
            if cut:
                text = raw[:limit].decode("utf-8", errors="ignore")
                truncated += 1
            con.execute("INSERT OR REPLACE INTO item_attachment(item_id, name, content, sha, truncated, updated_at) VALUES (?,?,?,?,?,?)",
                        (iid, a, text, _sha(text), int(cut), now))
    if truncated:
        warns.append(f"{truncated} 个附件超过大小上限，已截断")
    digest = _sha(json.dumps(batch["items"], ensure_ascii=False, sort_keys=True))
    con.execute("INSERT INTO batch(id, request_id, module_id, period, received_at, via, status, items, errors, digest) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)", (bid, req["id"], req["module_id"], period, now, via, "accepted",
                                                 len(batch["items"]), json.dumps({"errors": [], "warnings": warns}, ensure_ascii=False), digest))
    if req["status"] in ("issued", "accepted"):
        con.execute("UPDATE data_request SET status='delivering', updated_at=? WHERE id=?", (now, req["id"]))
    con.commit()
    db.event(con, "batch.accepted", req["workspace_id"], batch=bid, items=len(batch["items"]))
    con.commit()
    events.publish(events.BATCH_ACCEPTED, req["workspace_id"], con=con, batch=bid, items=len(batch["items"]))
    return {"batch_id": bid, "status": "accepted", "items": len(batch["items"]), "errors": [], "warnings": warns}


def batches(con: sqlite3.Connection, wid: str, limit: int = 10) -> list[dict]:
    out = []
    for r in con.execute("SELECT b.* FROM batch b JOIN data_request q ON q.id = b.request_id WHERE q.workspace_id=? "
                         "ORDER BY b.received_at DESC LIMIT ?", (wid, limit)):
        e = json.loads(r["errors"] or "{}")
        out.append({"id": r["id"], "period": r["period"], "received_at": r["received_at"], "via": r["via"],
                    "status": r["status"], "items": r["items"], "errors": e.get("errors", []), "warnings": e.get("warnings", [])})
    return out


def has_accepted(con: sqlite3.Connection, wid: str) -> bool:
    return con.execute("SELECT 1 FROM batch b JOIN data_request q ON q.id = b.request_id WHERE q.workspace_id=? "
                       "AND b.status='accepted' LIMIT 1", (wid,)).fetchone() is not None


# ---------------------------------------------------------------- 文件收件箱

def scan_inbox(con: sqlite3.Connection) -> list[dict]:
    """处理 data/inbox/<request_id>/<batch_id>/ 下带 _READY、还没有 _RESULT.json 的批次目录。"""
    done = []
    for rdir in protocol.request_dirs("req-"):
        try:
            req = get(con, rdir.name)
        except RequestError:
            continue
        if req["status"] == "cancelled":
            continue
        for bdir in protocol.ready_batches(rdir):
            try:
                res = receive(con, req, protocol.read_batch(bdir, "items", "items.jsonl"), "file")
            except (OSError, ValueError) as e:
                res = {"batch_id": bdir.name, "status": "rejected", "items": 0, "errors": [f"读取批次文件失败：{e}"[:300]]}
            protocol.write_result(bdir, res)
            done.append(dict(res, workspace_id=req["workspace_id"]))
    return done
