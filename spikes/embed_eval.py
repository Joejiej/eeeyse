"""P0 选型测试：嵌入模型召回效果（向量 / 关键词 / 混合）。

语料：config.toml 中 sources.github_ai.summaries 目录下的 summaries*.json 里每个项目的中英速读各一篇；查询：embed_queries.jsonl（50 条，中英混合，不含项目名）。
指标：R@1、R@5、MRR（按项目去重）。只读本地文件 + 本机 Ollama，不联网。
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLLAMA = "http://127.0.0.1:11434/api/embed"
import sys
sys.path.insert(0, str(ROOT))
from eeeyse import config  # noqa: E402

SUMMARIES = config.load().summaries_dir
QWEN_INSTRUCT = "Instruct: Given a user's need, retrieve the open-source project that fits it\nQuery: "


def docs() -> list[tuple[str, str]]:
    out = []
    for f in ("summaries.json", "summaries.en.json"):
        for name, s in json.loads((SUMMARIES / f).read_text(encoding="utf-8")).items():
            text = " ".join([s["tagline"], s["what"], *s.get("highlights", []), s.get("audience", "")])
            out.append((name, text))
    return out


def embed(model: str, texts: list[str]) -> list[list[float]]:
    vecs = []
    for i in range(0, len(texts), 16):
        body = json.dumps({"model": model, "input": texts[i:i + 16]}).encode()
        req = urllib.request.Request(OLLAMA, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=300) as r:
            vecs += json.loads(r.read())["embeddings"]
    return vecs


def cos(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)


def dedupe(ranked: list[str]) -> list[str]:
    seen, out = set(), []
    for n in ranked:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def score(results: list[list[str]], answers: list[str]) -> dict:
    r1 = r5 = mrr = 0.0
    for ranked, a in zip(results, answers):
        if a in ranked:
            k = ranked.index(a) + 1
            r1 += k == 1
            r5 += k <= 5
            mrr += 1 / k
    n = len(answers)
    return {"R@1": round(r1 / n, 3), "R@5": round(r5 / n, 3), "MRR": round(mrr / n, 3)}


def bm25_rank(D, queries) -> list[list[str]]:
    con = sqlite3.connect(":memory:")
    con.execute("CREATE VIRTUAL TABLE f USING fts5(name UNINDEXED, body, tokenize='trigram')")
    con.executemany("INSERT INTO f VALUES (?,?)", D)
    out = []
    for q in queries:
        terms = [t for t in q.replace('"', " ").split() if len(t) >= 3]
        # 中文无空格：切成 3 字片段做 OR 查询
        grams = set(terms) | {q[i:i + 3] for i in range(len(q) - 2) if not any(c.isspace() for c in q[i:i + 3])}
        expr = " OR ".join('"' + g.replace('"', "") + '"' for g in grams if len(g) >= 3) or '""'
        rows = con.execute("SELECT name FROM f WHERE f MATCH ? ORDER BY bm25(f) LIMIT 40", (expr,)).fetchall()
        out.append(dedupe([r[0] for r in rows]))
    return out


def rrf(*lists, k=60) -> list[str]:
    s: dict[str, float] = {}
    for L in lists:
        for i, n in enumerate(L):
            s[n] = s.get(n, 0) + 1 / (k + i + 1)
    return sorted(s, key=lambda n: -s[n])


def main():
    D = docs()
    Q = [json.loads(l) for l in (Path(__file__).parent / "embed_queries.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    qs, ans = [q["q"] for q in Q], [q["a"] for q in Q]
    print(f"语料 {len(D)} 篇（{len({d[0] for d in D})} 个项目），查询 {len(qs)} 条")
    kw = bm25_rank(D, qs)
    print(f"{'BM25 (FTS5 trigram)':28s}", score(kw, ans))
    for model, prefix in (("qwen3-embedding:0.6b", QWEN_INSTRUCT), ("bge-m3", "")):
        t = time.time()
        dv = embed(model, [d[1] for d in D])
        qv = embed(model, [prefix + q for q in qs])
        dt = time.time() - t
        vec = [dedupe([D[j][0] for j in sorted(range(len(D)), key=lambda j: -cos(v, dv[j]))]) for v in qv]
        hyb = [rrf(a, b) for a, b in zip(vec, kw)]
        print(f"{model + ' 向量':28s}", score(vec, ans), f"维度 {len(dv[0])} 用时 {dt:.1f}s")
        print(f"{model + ' + BM25 混合':28s}", score(hyb, ans))
        miss = [(q, a, v[:3]) for q, a, v in zip(qs, ans, vec) if v[0] != a]
        for q, a, top in miss[:6]:
            print(f"    ✗ {q[:28]}… 期望 {a} · 实得 {top[0]}")


if __name__ == "__main__":
    main()
