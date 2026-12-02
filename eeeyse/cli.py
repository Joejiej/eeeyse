"""命令行入口：eeeyse doctor · serve · db migrate|rebuild|stats · ingest · board · ask · brief · collect"""
from __future__ import annotations

import argparse
import json
import sys

from eeeyse import server
from eeeyse.acquire import collect
from eeeyse.acquire import daily as acquire_daily
from eeeyse.data.sources.github import boards
from eeeyse.core import config
from eeeyse.core import db
from eeeyse.data.sources.github import ingest
from eeeyse.features import daily
from eeeyse.features.system import doctor
from eeeyse.llm import runner


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):      # Windows 控制台重定向时默认不是 UTF-8，中文与符号会报错
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure and (stream.encoding or "").lower().replace("-", "") != "utf8":
            reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="eeeyse")
    sub = ap.add_subparsers(dest="cmd", required=True)
    dr = sub.add_parser("doctor", help="安装自检：环境、配置、数据库、密钥库、模型、示例数据、端口")
    dr.add_argument("--offline", action="store_true", help="跳过联网检查（服务商连接测试）")
    dr.add_argument("--json", action="store_true", help="输出 JSON")
    d = sub.add_parser("db", help="数据库")
    d.add_argument("action", choices=["migrate", "rebuild", "stats"])
    i = sub.add_parser("ingest", help="导入快照（幂等）")
    i.add_argument("--force", action="store_true")
    b = sub.add_parser("board", help="输出某天的日榜 JSON")
    b.add_argument("--day")
    ak = sub.add_parser("ask", help="用某个角色当前配置的模型真实调用一次（会消耗 token）")
    ak.add_argument("--role", required=True)
    ak.add_argument("--system", default="")
    ak.add_argument("prompt")
    br = sub.add_parser("brief", help="为日报项目写速读或原始描述译文：stdin 读 JSON，stdout 输出 JSON（会调用模型）")
    br.add_argument("--input", help="从文件读，不给则读 stdin")
    sv = sub.add_parser("serve", help="启动本地服务（设置页 http://127.0.0.1:8770/settings）")
    sv.add_argument("--port", type=int, default=8770)
    c = sub.add_parser("collect", help="信息搜集：按配置抓取外部源")
    c.add_argument("--daily", action="store_true", help="采集示例日报快照与 README（token 在设置页配置）")
    c.add_argument("--force", action="store_true", help="配合 --daily 强制重采当天快照")
    c.add_argument("--source", help="只跑某个源 id")
    c.add_argument("--all", action="store_true", help="跑所有已启用的源（默认）")
    args = ap.parse_args(argv)
    if args.cmd == "doctor":
        checks = doctor.run(online=not args.offline)
        print(json.dumps(doctor.as_dicts(checks), ensure_ascii=False, indent=1) if args.json else doctor.render(checks))
        return 1 if any(c.status == doctor.ERROR for c in checks) else 0
    if args.cmd == "ask":
        c = db.connect(config.load())
        db.migrate(c, config.load())
        try:
            r = runner.run(c, args.role, args.prompt, system=args.system, purpose="ask")
        except runner.RunError as e:
            print(f"无法运行：{e}", file=sys.stderr)
            return 1
        if r.ok:
            print(r.text)
            print(f"\n— {r.provider_id}/{r.model}{'（备用）' if r.used_fallback else ''} · {r.latency_ms} ms · "
                  f"{r.tokens_in}+{r.tokens_out} tok", file=sys.stderr)
            return 0
        print("调用失败：\n  " + "\n  ".join(r.errors), file=sys.stderr)
        return 1
    if args.cmd == "brief":
        if args.input:
            with open(args.input, encoding="utf-8") as f:
                payload = json.load(f)
        else:
            payload = json.load(sys.stdin)
        c = db.connect(config.load())
        db.migrate(c, config.load())
        try:
            print(json.dumps(daily.run_briefs(c, payload), ensure_ascii=False))
        except Exception as e:  # noqa: BLE001 —— 给调用方一个可解析的失败结果
            print(json.dumps({"error": str(e)[:300], "results": []}, ensure_ascii=False))
            return 1
        return 0
    if args.cmd == "serve":
        server.run(args.port)
        return 0

    cfg = config.load()
    if args.cmd == "db" and args.action == "rebuild":
        for suffix in ("", "-wal", "-shm"):
            p = cfg.db.with_name(cfg.db.name + suffix)
            if p.exists():
                p.unlink()
    con = db.connect(cfg)
    applied = db.migrate(con, cfg)
    if args.cmd == "collect":
        if args.daily:
            result = acquire_daily.run(con, cfg, force=args.force)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["status"] == "ok" else 1
        res = collect.run(con, cfg, only=args.source)
        if not res:
            print("没有可运行的源，检查 config.toml 的 [sources.*]")
            return 1
        for sid, st in res.items():
            extra = f"  {st['error']}" if st.get("error") else ""
            print(f"{sid:<16}{st['status']:<9}{st.get('items', 0):>4} 条  {st.get('ms', 0):>5}ms{extra}")
        return 0
    if args.cmd == "db":
        if args.action == "rebuild":
            res = ingest.ingest_all(con, cfg)
            with con:
                db.event(con, "rebuild", None, files=len(res))
            print(f"重建完成：{cfg.db}（迁移 {len(applied)} 个，导入 {len(res)} 份快照）")
        elif args.action == "migrate":
            print("已是最新" if not applied else f"已应用：{', '.join(applied)}")
        else:
            for t in ("snapshot", "repo", "repo_stat", "repo_rule", "event"):
                print(f"{t:10s} {con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
    elif args.cmd == "ingest":
        try:
            for name, st in ingest.ingest_all(con, cfg, force=args.force).items():
                print(f"{name}: {st}")
        except ingest.IngestError as e:
            with con:
                db.event(con, "ingest.error", None, msg=str(e))
            print(f"导入失败：{e}", file=sys.stderr)
            return 1
    elif args.cmd == "board":
        print(json.dumps(boards.daily(con, cfg, args.day), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
