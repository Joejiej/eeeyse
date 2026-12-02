#!/usr/bin/env python3
"""公开前检查：仓库公开或推送前，找出不该公开的内容（《公开发布规划》§3.5）。

检查项：
1. 已跟踪文件里的密钥、本机路径、用户名、邮箱；
2. 已跟踪的数据文件（数据库、data/ 等目录）；
3. 必备文件（LICENSE、README.md、config.example.toml）；
4. 加 --history 时，再查全部提交记录的内容与作者信息。

本机用户名、主目录、git 邮箱自动加入检查；其他要查的字符串用 --pattern 追加。
只读，不改任何文件。发现问题时退出码为 1。

    uv run python scripts/public_check.py
    uv run python scripts/public_check.py --history --pattern com.example
"""
from __future__ import annotations

import argparse
import getpass
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRETS = (r"sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{10,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}"
           r"|github_pat_[A-Za-z0-9_]{30,}|AIza[0-9A-Za-z_-]{30,}|xox[abp]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY")
SECRET_ALLOW = ("sk-test-1234567890abcd",)      # 测试里的假 key
DATA = re.compile(r"^(data|reports|site|logs|\.backup)/|\.db(-wal|-shm)?$|(^|/)config\.toml$")
REQUIRED = ("LICENSE", "README.md", "config.example.toml")


def git(*args: str) -> str:
    return subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def personal_patterns(extra: list[str], local: bool = True) -> dict[str, str]:
    """{说明: 正则}。local 为假时不查本机主目录、用户名和 git 邮箱（CI 机器上没有意义）。

    用户名太短（少于 4 个字符）时不查，避免误报。
    """
    pats: dict[str, str] = {"本机路径（macOS/Windows）": r"/Users/[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+\\"}
    for p in extra:
        pats[f"自定义：{p}"] = re.escape(p)
    if not local:
        return pats
    home = Path.home()
    pats["本机主目录"] = re.escape(str(home)) + "|" + re.escape(home.as_posix())
    user = getpass.getuser()
    if len(user) >= 4:
        pats["本机用户名"] = r"(^|[^A-Za-z0-9])" + re.escape(user) + r"([^A-Za-z0-9]|$)"     # git grep 的 ERE 不支持 \b
    email = git("config", "user.email").strip()
    if email:
        pats["git 邮箱"] = re.escape(email)
    return pats


def grep_tracked(pattern: str) -> list[str]:
    out = git("grep", "-n", "-I", "-E", "-e", pattern)
    return [line for line in out.splitlines() if line and not any(a in line for a in SECRET_ALLOW)]


def check_tracked(pats: dict[str, str]) -> list[tuple[str, list[str]]]:
    found = [("疑似密钥", grep_tracked(SECRETS))]
    found += [(name, grep_tracked(p)) for name, p in pats.items()]
    files = git("ls-files").splitlines()
    found.append(("已跟踪的数据文件或个人配置", [f for f in files if DATA.search(f)]))
    found.append(("缺少必备文件", [f for f in REQUIRED if not (ROOT / f).is_file()]))
    return found


def check_history(pats: dict[str, str]) -> list[tuple[str, list[str]]]:
    found = []
    for name, p in {"疑似密钥": SECRETS, **pats}.items():
        commits = git("log", "--all", "--extended-regexp", "--format=%h %s", "-G", p).splitlines()
        commits = [c for c in commits if c]
        if name == "疑似密钥" and commits:     # 只出现假 key 的提交不算
            commits = [c for c in commits if _secret_in_commit(c.split()[0])]
        found.append((f"提交记录 · {name}", commits))
    authors = sorted(set(git("log", "--all", "--format=%an <%ae>|%cn <%ce>").replace("|", "\n").splitlines()) - {""})
    found.append(("提交记录 · 作者与提交者（公开后可见，供确认）", authors))
    return found


def _secret_in_commit(sha: str) -> bool:
    diff = git("show", "--format=", sha)
    return any(m.group(0) not in SECRET_ALLOW for m in re.finditer(SECRETS, diff))


def main() -> int:
    ap = argparse.ArgumentParser(description="公开前检查")
    ap.add_argument("--history", action="store_true", help="同时检查全部提交记录")
    ap.add_argument("--pattern", action="append", default=[], help="追加要查的字符串，可多次使用")
    ap.add_argument("--no-local", action="store_true", help="不查本机主目录、用户名和 git 邮箱（CI 用）")
    ap.add_argument("--limit", type=int, default=20, help="每项最多显示多少条")
    args = ap.parse_args()
    pats = personal_patterns(args.pattern, local=not args.no_local)
    results = check_tracked(pats)
    if args.history:
        results += check_history(pats)
    problems = 0
    for name, hits in results:
        info = name.startswith("提交记录 · 作者")
        mark = "·" if info else ("✗" if hits else "✓")
        print(f"{mark} {name}：{len(hits)} 处" if not info else f"{mark} {name}：{len(hits)} 个")
        for h in hits[:args.limit]:
            print(f"    {h[:160]}")
        if len(hits) > args.limit:
            print(f"    …… 还有 {len(hits) - args.limit} 处")
        problems += 0 if info else len(hits)
    print(f"\n{'通过' if not problems else f'未通过：共 {problems} 处需要处理'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
