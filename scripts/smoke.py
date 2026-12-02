#!/usr/bin/env python3
"""启动冒烟（CI 用，macOS 与 Windows 通用）：起一个本地服务，确认首页、健康检查和配置引导接口正常，再关掉。

- 用 `eeeyse.app:create_app` 起服务：与 `eeeyse serve` 是同一个应用，但不装可选的启动采集插件，CI 里不对外取数。
- 关闭后台巡检（EEEYSE_AUTOPILOT=off），不调用模型。
- 默认端口 8770，可用 --port 改。30 秒内没起来算失败，并打印服务的输出。

    uv run python scripts/smoke.py
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def get(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, r.read().decode("utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--timeout", type=float, default=30)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    env = dict(os.environ, EEEYSE_AUTOPILOT="off", EEEYSE_PORT=str(args.port), PYTHONUTF8="1")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "eeeyse.app:create_app", "--factory",
                             "--host", "127.0.0.1", "--port", str(args.port), "--log-level", "warning"],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + args.timeout
        while True:
            try:
                status, body = get(base + "/api/health")
                break
            except OSError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    print("✗ 服务没有起来")
                    return 1
                time.sleep(0.5)
        health = json.loads(body)
        assert status == 200 and health.get("ok"), body
        print(f"✓ /api/health：版本 {health.get('version')}")
        status, page = get(base + "/")
        assert status == 200 and "工作台" in page, f"首页异常：{status}"
        print("✓ 首页：200")
        status, body = get(base + "/api/setup")
        assert status == 200 and "ready" in json.loads(body), body
        print(f"✓ /api/setup：{body}")
        return 0
    except AssertionError as e:
        print(f"✗ {e}")
        return 1
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        text = (out or b"").decode("utf-8", "replace").strip()
        if text:
            print("—— 服务输出 ——\n" + text[-3000:])


if __name__ == "__main__":
    sys.exit(main())
