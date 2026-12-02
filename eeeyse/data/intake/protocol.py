"""交付协议的公共部分（L2）：需求单文件、令牌、收件箱目录。条目交付（items）与信号交付（signals）共用。

- 需求单文件写在 data/requests/<需求单>.json，权限 0600（文件里有令牌）；数据库只存令牌的哈希。
- 文件交付放在 data/inbox/<需求单>/<批次>/，写完最后放 _READY；处理结果写回 _RESULT.json。
- 交付格式各自校验，见 items.py（eeeyse.batch/1）与 signals.py（eeeyse.signals/1）；契约见《模块/02-数据接入》。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Iterator
from pathlib import Path

from eeeyse.core import config

BATCH_ID_PATTERN = r"^[A-Za-z0-9_.:-]{4,80}$"


def dirs() -> tuple[Path, Path]:
    """(需求单目录, 收件箱目录)"""
    base = Path(config.load().db).parent
    return base / "requests", base / "inbox"


def port() -> int:
    return int(os.environ.get("EEEYSE_PORT", "8770"))


def base_url() -> str:
    return f"http://127.0.0.1:{port()}"


def new_token() -> str:
    return secrets.token_urlsafe(24)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def token_ok(token: str | None, token_hash: str) -> bool:
    return bool(token) and secrets.compare_digest(hash_token(token or ""), token_hash)


def outbox_file(rid: str) -> Path:
    return dirs()[0] / f"{rid}.json"


def write_outbox(rid: str, spec: dict, token: str) -> Path:
    """写需求单文件（含令牌，只有本机用户可读），并建好该需求单的收件箱目录。"""
    outbox, inbox = dirs()
    outbox.mkdir(parents=True, exist_ok=True)
    (inbox / rid).mkdir(parents=True, exist_ok=True)
    path = outbox / f"{rid}.json"
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(spec, token=token), f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


def request_dirs(prefix: str = "") -> Iterator[Path]:
    """收件箱下的需求单目录（可按前缀过滤，如 hreq-）。"""
    _, inbox = dirs()
    if not inbox.is_dir():
        return
    yield from sorted(p for p in inbox.iterdir() if p.is_dir() and p.name.startswith(prefix))


def ready_batches(rdir: Path) -> Iterator[Path]:
    """带 _READY、还没有 _RESULT.json 的批次目录。"""
    yield from (b for b in sorted(p for p in rdir.iterdir() if p.is_dir())
                if (b / "_READY").exists() and not (b / "_RESULT.json").exists())


def read_batch(bdir: Path, list_name: str, lines_file: str) -> dict:
    """读文件交付的批次：manifest.json + 每行一个对象的 jsonl。"""
    batch = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
    batch[list_name] = [json.loads(x) for x in (bdir / lines_file).read_text(encoding="utf-8").splitlines() if x.strip()]
    batch.setdefault("batch_id", bdir.name)
    return batch


def write_result(bdir: Path, res: dict) -> None:
    (bdir / "_RESULT.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
