"""示例任务每日采集：配置路径、跨进程互斥、快照与摘录、状态与幂等。

只调用数据接入公开函数；不引用功能层、报告脚本或其他仓库。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3

from eeeyse.core import db
from eeeyse.data.sources.github import boards, ingest, periods
from . import credentials, github


def options(cfg) -> dict:
    return (cfg.sources or {}).get("github_ai", {})


def state_dir(cfg) -> Path:
    return cfg.root / "data" / "acquire"


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def status(cfg) -> dict:
    return read_json(state_dir(cfg) / "github-daily.json", {}) or {"status": "pending", "message": "等待首次采集"}


def complete(cfg, day: str) -> bool:
    snap = read_json(cfg.snapshots / f"{day}.json", {})
    board = read_json(cfg.board, {})
    pb = read_json(cfg.summaries_dir / "period_boards.json", {})
    if snap.get("date") != day or not snap.get("repos") or board.get("date") != day or not pb.get("boards"):
        return False
    for name in selected_repos(board, pb):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or ".." in name:
            return False
        path = cfg.summaries_dir / "readmes" / (name.replace("/", "__", 1) + ".md")
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            return False
    return (cfg.summaries_dir / "readmes" / "manifest.json").is_file()


def record(cfg, state: str, message: str, **extra) -> dict:
    value = {"status": state, "message": message, "at": datetime.now(github.TZ).isoformat(), **extra}
    write_json(state_dir(cfg) / "github-daily.json", value)
    return value


@contextmanager
def run_lock(cfg):
    """独立 SQLite 的写锁只用于互斥，兼容 Windows；进程退出即释放，不锁业务数据库。"""
    path = state_dir(cfg) / "runner.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=0)
    try:
        try:
            con.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower():
                raise
            yield False
        else:
            yield True
    finally:
        con.close()


def selected_repos(board: dict, period_boards: dict) -> dict:
    repos = {}
    for group in [board, *(board.get("categories") or {}).values()]:
        for key in ("top", "growth"):
            for rec in group.get(key, []):
                repos.setdefault(rec["full_name"], rec)
    for names in (period_boards.get("boards") or {}).values():
        for name in names:
            repos.setdefault(name, {"full_name": name})
    return repos


def clean_readme(text: str) -> str:
    text = re.sub(r"<img[^>]*>|!\[[^\]]*\]\([^)]*\)", "", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return "\n".join(line for line in text.splitlines() if line.strip())[:12000]


def fetch_readmes(cfg, client, repos: dict) -> list[dict]:
    out = cfg.summaries_dir / "readmes"
    out.mkdir(parents=True, exist_ok=True)
    old = read_json(out / "manifest.json", []) or []
    manifest = {r["repo"]: r for r in old if isinstance(r, dict) and "repo" in r}
    results = []
    for name, rec in repos.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or ".." in name:
            raise ValueError("README 名单包含无效仓库名称")
        path = out / (name.replace("/", "__", 1) + ".md")
        row = {"repo": name, "ok": True, "file": str(path), "description": rec.get("description", ""),
               "topics": rec.get("topics", []), "stars": rec.get("stars"), "language": rec.get("language")}
        try:
            if not path.is_file() or not path.read_text(encoding="utf-8").strip():
                text = clean_readme(client.readme(name))
                if not text.strip():
                    raise github.FetchError("README 清洗后为空")
                temp = path.with_suffix(".tmp")
                temp.write_text(text, encoding="utf-8")
                temp.replace(path)
        except github.FetchError as exc:
            row = {"repo": name, "ok": False, "error": str(exc)}
        manifest[name] = row
        results.append(row)
        write_json(out / "manifest.json", list(manifest.values()))
    if not repos:
        write_json(out / "manifest.json", list(manifest.values()))
    return results


def _period_boards(con, day: str) -> dict:
    snaps = periods.snapshots_from_db(con)
    now = datetime.fromisoformat(day).date()
    result = {"boards": {}}
    for kind in ("week", "month"):
        for n in (-1, 0):
            p = periods.compute_period(kind, periods.shift(kind, now, n), snaps)
            if p:
                names = selected_repos(p, {})
                names.update({r["full_name"]: r for r in p.get("newcomers", [])})
                result["boards"][f"{kind}-{p['label']}"] = list(names)
    return result


def run(con, cfg, *, force: bool = False, now: datetime | None = None) -> dict:
    now = now or datetime.now(github.TZ)
    day = now.date().isoformat()
    with run_lock(cfg) as acquired:
        if not acquired:
            return {"status": "running", "message": "另一进程正在采集"}
        try:
            snapshot_path = cfg.snapshots / f"{day}.json"
            previous = status(cfg)
            if (not force and previous.get("day") == day and previous.get("status") == "ok"
                    and complete(cfg, day)):
                ingest.ingest_all(con, cfg)
                return previous
            token = credentials.get_token()
            if not token:
                return record(cfg, "missing_token", "请在设置页「GitHub 数据采集」配置自己的 GitHub token", day=day)
            record(cfg, "running", "正在采集 GitHub 快照与 README，页面可继续使用", day=day)
            client = github.Client(token)
            snap = read_json(snapshot_path)
            if force or not snap or snap.get("date") != day:
                snap = github.snapshot(client, now, cfg.new_window_days)
                ingest.validate(snap, snapshot_path)
                write_json(snapshot_path, snap)
            ingest.ingest_all(con, cfg)
            board = boards.daily(con, cfg, day)
            write_json(cfg.board, board)
            period_boards = _period_boards(con, day)
            write_json(cfg.summaries_dir / "period_boards.json", period_boards)
            results = fetch_readmes(cfg, client, selected_repos(board, period_boards))
            failed = sum(not r["ok"] for r in results)
            message = f"{day} 快照已导入，README {len(results) - failed}/{len(results)}"
            state = record(cfg, "partial" if failed else "ok", message, day=day,
                           repos=snap["universe_size"], readmes=len(results), readme_failures=failed)
        except (credentials.CredentialError, github.FetchError) as exc:
            state = record(cfg, "failed", str(exc), day=day)
        except Exception:
            state = record(cfg, "failed", "采集或数据写入失败，请检查数据目录权限与配置后重试", day=day)
        db.event(con, "acquire.daily", "github-ai", **state)
        con.commit()
        return state


def due(cfg, *, startup: bool = False, now: datetime | None = None) -> bool:
    if not options(cfg).get("enabled", True):
        return False
    now = now or datetime.now(github.TZ)
    state = status(cfg)
    if state.get("day") == now.date().isoformat() and state.get("status") == "ok":
        return not complete(cfg, now.date().isoformat())
    if startup:
        return True
    if now.strftime("%H:%M") < str(options(cfg).get("daily_at", "09:30")):
        return False
    try:
        last = datetime.fromisoformat(state["at"])
    except (KeyError, ValueError):
        return True
    return now - last >= timedelta(minutes=15)
