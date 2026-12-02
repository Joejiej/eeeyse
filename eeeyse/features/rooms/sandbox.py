"""研讨室 B 档试验：在沙箱里运行专家写的 Python 脚本（《研讨室-设计》§3.4.3）。

- 每间研讨室一个工作目录 data/rooms/<room>/：inputs/（开室快照导出的数据、钉入材料、上传文件）、runs/<E编号>/（脚本与产出）。
- 用 macOS 自带的 sandbox-exec 运行，只用标准库（python -I -S）：
  禁止联网；只能写本次运行目录；主目录下只能读 Python 运行环境与本研讨室目录。
- CPU 时间 60 秒、墙钟 120 秒、单个文件 5 MB、产出总量 2 MB。
- 只在用户批准试验后调用。
- 只在 macOS 上可用；其他系统上 available() 为假，界面说明原因（ADR-0011）。
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from eeeyse.core import genui
from eeeyse.core import config
from eeeyse.features.rooms import tools as room_tools

try:
    import resource                  # 仅 Unix；Windows 上没有，B 档试验随之关闭
except ImportError:                  # pragma: no cover - 平台相关
    resource = None

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
CPU_SECONDS = 60
WALL_SECONDS = 120
MAX_FILE = 5 * 1024 * 1024
MAX_OUTPUT = 2 * 1024 * 1024
MAX_STREAM = 64 * 1024


class SandboxError(RuntimeError):
    pass


def available() -> bool:
    return sys.platform == "darwin" and resource is not None and os.path.exists(SANDBOX_EXEC)


def room_dir(rid: str) -> Path:
    if not re.fullmatch(r"r-[0-9a-f]{6}", rid):
        raise SandboxError("研讨室编号不合法")
    return Path(config.load().db).parent.resolve() / "rooms" / rid


def _safe(name: str) -> str:
    return re.sub(r"[^\w.\-一-鿿]+", "_", name)[:80] or "file"


# ---------------------------------------------------------------- 输入

def inputs_listing(con: sqlite3.Connection, rid: str) -> str:
    """给专家看的输入文件清单（运行前会生成在 inputs/ 下）。"""
    mats = con.execute("SELECT id, kind, title FROM room_material WHERE room_id=? ORDER BY id", (rid,)).fetchall()
    lines = ["inputs/items.csv — every item in the snapshot: key,title,category,metric,delta,growth_pct,language,license,created_at,url",
             "inputs/series.json — {item key: [[date, metric], ...]} up to the snapshot day, for pinned items and the 30 biggest movers",
             "inputs/room.json — the room's title, question and snapshot day"]
    for m in mats:
        ext = ".json" if m["kind"] == "item" else (Path(m["title"]).suffix if m["kind"] == "upload" else ".txt")
        lines.append(f"inputs/materials/M{m['id']}{ext or '.txt'} — {m['kind']} · {m['title']}")
    return "\n".join(lines)


def prepare(con: sqlite3.Connection, rid: str) -> Path:
    r = con.execute("SELECT * FROM room WHERE id=?", (rid,)).fetchone()
    base = room_dir(rid)
    inp = base / "inputs"
    if inp.exists():
        shutil.rmtree(inp)
    (inp / "materials").mkdir(parents=True)
    ds = room_tools.dataset(con, r["workspace_id"], r["snapshot_day"])
    with open(inp / "items.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["key", "title", "category", "metric", "delta", "growth_pct", "language", "license", "created_at", "url"])
        for x in ds["rows"].values():
            w.writerow([x["key"], x["title"], x["category_label"], x["metric"], x["delta"], x["growth_pct"], x.get("language") or "",
                        x.get("license") or "", x.get("created_at") or "", x.get("url") or ""])
    pinned = [m["ref"] for m in con.execute("SELECT ref FROM room_material WHERE room_id=? AND kind='item'", (rid,))]
    movers = [x["key"] for x in sorted(ds["rows"].values(), key=lambda x: (x["delta"] if x["delta"] is not None else -1e18), reverse=True)[:30]]
    (inp / "series.json").write_text(json.dumps(ds["series"](list(dict.fromkeys(pinned + movers))), ensure_ascii=False), encoding="utf-8")
    (inp / "room.json").write_text(json.dumps({"title": r["title"], "question": r["question"], "snapshot_day": ds["day"]}, ensure_ascii=False), encoding="utf-8")
    for m in con.execute("SELECT * FROM room_material WHERE room_id=?", (rid,)):
        ext = ".json" if m["kind"] == "item" else (Path(m["title"]).suffix if m["kind"] == "upload" else ".txt")
        (inp / "materials" / f"M{m['id']}{ext or '.txt'}").write_text(m["content"], encoding="utf-8")
    return base


# ---------------------------------------------------------------- 沙箱规则

def _q(p: Path | str) -> str:
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(room: Path, run: Path) -> str:
    home = Path.home().resolve()
    py_prefix = Path(sys.base_prefix).resolve()
    exe = Path(sys.executable)
    venv = Path(sys.prefix).resolve()
    return f"""(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write* (subpath {_q(run)}) (literal "/dev/null") (regex #"^/dev/tty") (regex #"^/dev/fd/"))
(deny file-read* (subpath {_q(home)}))
(allow file-read* (subpath {_q(room)}) (subpath {_q(py_prefix)}) (subpath {_q(venv)}) (literal {_q(exe)}))
(allow file-read-metadata)
"""


def _limits():
    assert resource is not None
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_FILE, MAX_FILE))
    os.setsid()


def execute(room: Path, run: Path, code: str) -> dict:
    """在沙箱里运行脚本，返回原始结果（退出码、输出、耗时、产出文件）。"""
    if not available():
        raise SandboxError("B 档试验只在 macOS 上可用（需要系统自带的 sandbox-exec）")
    run.mkdir(parents=True, exist_ok=True)
    (run / "script.py").write_text(code, encoding="utf-8")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(run), "LANG": "en_US.UTF-8", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    t0 = time.monotonic()
    timed_out = False
    try:
        p = subprocess.run([SANDBOX_EXEC, "-p", profile(room.resolve(), run.resolve()), sys.executable, "-I", "-S", "script.py"],
                           cwd=run, env=env, capture_output=True, timeout=WALL_SECONDS, preexec_fn=_limits)
        code_, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        timed_out, code_, out, err = True, -9, e.stdout or b"", e.stderr or b""
    dur = int((time.monotonic() - t0) * 1000)
    files, total = [], 0
    for f in sorted(run.iterdir()):
        if f.is_file() and f.name not in ("script.py",):
            size = f.stat().st_size
            total += size
            files.append({"name": f.name, "size": size})
    return {"exit": code_, "timed_out": timed_out, "stdout": out[:MAX_STREAM].decode("utf-8", "replace"),
            "stderr": err[:MAX_STREAM].decode("utf-8", "replace"), "duration_ms": dur, "files": files, "total_bytes": total}


def run(con: sqlite3.Connection, rid: str, eid: int, code: str) -> dict:
    """准备输入、运行、整理结果（组件 + 摘要 + 产出清单）。"""
    if not code.strip():
        raise SandboxError("试验脚本是空的")
    room = prepare(con, rid)
    run_dir = room / "runs" / f"E{eid}"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    raw = execute(room, run_dir, code)
    blocks, err = [], None
    rj = run_dir / "result.json"
    if rj.exists() and rj.stat().st_size <= 512 * 1024:
        try:
            blocks = genui.sanitize((json.loads(rj.read_text(encoding="utf-8")) or {}).get("blocks"))
        except (ValueError, AttributeError):
            err = "result.json 不是合法的 {\"blocks\": [...]}"
    if raw["timed_out"]:
        err = f"运行超过 {WALL_SECONDS} 秒，已终止"
    elif raw["exit"] in (-24, 152):                 # SIGXCPU：超过 CPU 时间上限
        err = f"CPU 时间超过 {CPU_SECONDS} 秒，已终止"
    elif raw["exit"] != 0:
        err = f"脚本退出码 {raw['exit']}：" + (raw["stderr"].strip().splitlines() or ["(无错误输出)"])[-1][:300]
    if raw["total_bytes"] > MAX_OUTPUT:
        err = (err + "；" if err else "") + "产出超过 2 MB，只保留清单"
    summary = raw["stdout"].strip()[-1500:]
    return {"blocks": blocks, "summary": summary, "error": err, "files": raw["files"], "stdout": raw["stdout"][-8000:],
            "stderr": raw["stderr"][-4000:], "exit": raw["exit"], "duration_ms": raw["duration_ms"]}


def output_file(rid: str, eid: int, name: str) -> Path:
    if "/" in name or name.startswith(".") or name == "script.py":
        raise SandboxError("文件名不合法")
    p = room_dir(rid) / "runs" / f"E{int(eid)}" / name
    if not p.is_file():
        raise SandboxError("没有这个文件")
    return p
