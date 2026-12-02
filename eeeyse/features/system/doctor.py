"""安装自检：`eeeyse doctor` 逐项检查运行环境，给出「正常 / 提示 / 错误」和修复建议（《公开发布规划》§3.2）。

- 只有「错误」会让命令以非零退出码结束；「提示」不影响启动，只说明某项功能暂不可用。
- 会创建数据目录、执行待执行的数据库迁移、导入已有快照，与服务启动时做的事相同；不调用模型、不采集。
- 联网检查只有一项：对已填 key 的服务商请求模型列表（不消耗 token）。`--offline` 跳过。
"""
from __future__ import annotations

import importlib
import socket
import sqlite3
import sys
from dataclasses import asdict, dataclass

import keyring

from eeeyse.core import config, db
from eeeyse.data.sources.github import freshness
from eeeyse.features import rooms
from eeeyse.llm import settings

OK, WARN, ERROR = "ok", "warn", "error"
MIN_PYTHON = (3, 12)
PORT = 8770
CORE_ROLES = ("concierge", "expert")        # 群聊面对用户的两个角色，没有就无法对话
REQUIRED_MODULES = ("fastapi", "uvicorn", "pydantic", "keyring", "sqlite_vec")


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def _python() -> Check:
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) < MIN_PYTHON:
        return Check("Python", ERROR, f"当前 {ver}，需要 3.12 或更高", "用 `uv sync` 安装，uv 会自动下载合适的 Python")
    return Check("Python", OK, ver)


def _modules() -> Check:
    missing = []
    for m in REQUIRED_MODULES:
        try:
            importlib.import_module(m)
        except ImportError:
            missing.append(m)
    if missing:
        return Check("依赖", ERROR, f"缺少 {', '.join(missing)}", "在项目目录运行 `uv sync`")
    return Check("依赖", OK, "已安装")


def _config(cfg: config.Config) -> Check:
    f = config.config_file(cfg.root)
    if f is None:
        return Check("配置文件", WARN, "没有 config.toml 和 config.example.toml，全部使用默认值",
                     "从仓库恢复 config.example.toml；需要改配置时复制为 config.toml")
    if f.name == "config.example.toml":
        return Check("配置文件", OK, "使用模板 config.example.toml（没有个人的 config.toml）")
    return Check("配置文件", OK, "使用 config.toml")


def _database(cfg: config.Config) -> tuple[Check, sqlite3.Connection | None]:
    try:
        con = db.connect(cfg)
        applied = db.migrate(con, cfg)
    except (OSError, sqlite3.Error) as e:
        return Check("数据库", ERROR, f"{cfg.db}：{e}", "检查数据目录是否可写，或在配置的 [paths] db 改到可写的位置"), None
    n = con.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    extra = f"，本次执行了 {len(applied)} 个迁移" if applied else ""
    return Check("数据库", OK, f"{cfg.db}（迁移 {n} 个{extra}）"), con


def _keyring() -> Check:
    try:
        kr = keyring.get_keyring()
        name = f"{type(kr).__module__}.{type(kr).__name__}"
        keyring.get_password(settings.KEYRING_SERVICE, "doctor-probe")
    except Exception as e:  # noqa: BLE001 —— 任何后端错误都转成提示
        return Check("系统密钥库", ERROR, f"无法访问：{e}", "macOS 用钥匙串、Windows 用凭据管理器；确认当前用户已登录桌面会话")
    if "fail" in name.lower() or "null" in name.lower():
        return Check("系统密钥库", ERROR, f"没有可用的后端（{name}）", "macOS 与 Windows 自带后端；其他系统需要安装 Secret Service 等后端")
    return Check("系统密钥库", OK, ".".join(name.rsplit(".", 2)[-2:]))


def _gaps(snap: dict) -> tuple[list[dict], list[dict], list[str]]:
    """返回 (已填 key 的服务商, 没有可用模型的角色, 其中面对用户的角色名)。"""
    prov = {p["id"]: p for p in snap["providers"]}
    usable = {pid for pid, p in prov.items() if p["enabled"] and (p["key_set"] or not p["needs_key"])}
    keyed = [p for p in snap["providers"] if p["enabled"] and p["key_set"]]
    unset = [r for r in snap["roles"] if r["role"] != "embedding" and not (r["provider_id"] in usable and r["model"])]
    return keyed, unset, [r["name"] for r in unset if r["role"] in CORE_ROLES]


def setup_status(con: sqlite3.Connection) -> dict:
    """页面引导用：面对用户的角色是否都有可用模型（不联网）。"""
    keyed, unset, core_unset = _gaps(settings.snapshot(con))
    return {"ready": not core_unset, "providers_with_key": len(keyed),
            "missing_core_roles": core_unset, "missing_roles": [r["name"] for r in unset]}


def _models(con: sqlite3.Connection, online: bool) -> list[Check]:
    keyed, unset, core_unset = _gaps(settings.snapshot(con))
    out = []
    if not keyed:
        out.append(Check("模型服务商", WARN, "还没有填写任何 API key",
                         "运行 `uv run eeeyse serve`，在设置页 http://127.0.0.1:8770/settings 选服务商、填 key"))
    else:
        out.append(Check("模型服务商", OK, "已填 key：" + "、".join(p["label"] for p in keyed)))
    if core_unset:
        out.append(Check("角色模型", WARN, f"{'、'.join(core_unset)}还没有可用的模型，群聊无法对话",
                         "在设置页「角色模型」里给这些角色选服务商和模型"))
    elif unset:
        out.append(Check("角色模型", WARN, f"{'、'.join(r['name'] for r in unset)}还没有可用的模型，相关功能会跳过",
                         "在设置页「角色模型」里补上"))
    else:
        out.append(Check("角色模型", OK, "各角色都已配置"))
    if online:
        for p in keyed:
            try:
                r = settings.test_provider(con, p["id"])
            except settings.SettingsError as e:
                r = {"ok": False, "msg": str(e)}
            out.append(Check(f"连接 {p['label']}", OK if r["ok"] else WARN, r["msg"],
                             "" if r["ok"] else "在设置页核对 key 与 Base URL，再点「测试」"))
    return out


def _example_data(con: sqlite3.Connection, cfg: config.Config) -> Check:
    try:
        r = freshness.check(con, cfg)
    except Exception as e:  # noqa: BLE001
        return Check("示例任务数据", WARN, f"检查失败：{e}")
    if r["status"] in ("ok", "waiting"):
        return Check("示例任务数据", OK, r["message"] or f"最新快照 {r['latest']}")
    if r["status"] == "no_source":
        return Check("示例任务数据", WARN, "还没有 GitHub AI 日报的数据，示例任务暂时为空",
                     f"在设置页「GitHub 数据采集」填写 token，启动后会在后台补齐；数据放在 {cfg.snapshots}")
    return Check("示例任务数据", WARN, r["message"])


def _port() -> Check:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", PORT))
        except OSError:
            return Check("端口", WARN, f"{PORT} 已被占用（可能 eeeyse 已在运行）",
                         f"已在运行就直接打开 http://127.0.0.1:{PORT}/ ；否则用 `uv run eeeyse serve --port 8771`")
    return Check("端口", OK, f"{PORT} 可用")


def _sandbox() -> Check:
    if rooms.sandbox_available():
        return Check("研讨室 B 档试验", OK, "可用（macOS sandbox-exec）")
    return Check("研讨室 B 档试验", OK, "本系统不支持，已关闭；A 档分析照常可用")


def run(online: bool = True) -> list[Check]:
    checks = [_python(), _modules()]
    cfg = config.load()
    checks.append(_config(cfg))
    dbc, con = _database(cfg)
    checks += [dbc, _keyring()]
    if con is not None:
        try:
            checks += _models(con, online)
            checks.append(_example_data(con, cfg))
        finally:
            con.close()
    checks += [_port(), _sandbox()]
    return checks


MARK = {OK: "✓", WARN: "!", ERROR: "✗"}


def render(checks: list[Check]) -> str:
    lines = []
    for c in checks:
        lines.append(f"{MARK[c.status]} {c.name}：{c.detail}")
        if c.fix and c.status != OK:
            lines.append(f"    → {c.fix}")
    errors = sum(c.status == ERROR for c in checks)
    warns = sum(c.status == WARN for c in checks)
    lines.append("")
    lines.append("有错误，按上面的提示处理后再启动" if errors else
                 f"可以启动：uv run eeeyse serve{f'（另有 {warns} 项提示，见上）' if warns else ''}")
    return "\n".join(lines)


def as_dicts(checks: list[Check]) -> list[dict]:
    return [asdict(c) for c in checks]
