import json
from pathlib import Path


from conftest import make_root, open_db
from eeeyse import config
from eeeyse.acquire import collect
from eeeyse.acquire import sources

RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>First</title><link>https://example.com/1</link><description>&lt;b&gt;hello&lt;/b&gt;</description></item>
<item><title>Second</title><link>https://example.com/2</link><description>world</description></item>
</channel></rss>"""


def _with_sources(root: Path, extra: str):
    p = root / "config.toml"
    p.write_text(p.read_text(encoding="utf-8") + extra, encoding="utf-8")
    config.load.cache_clear()


def test_collect_rss_and_idempotent(tmp_root):
    root = make_root(tmp_root, {})
    (root / "data" / "feed.xml").write_text(RSS, encoding="utf-8")
    _with_sources(root, f'\n[sources.feed]\ntype="rss"\nlabel="测试"\nurl="{(root / "data" / "feed.xml").as_uri()}"\n')
    cfg, con = open_db(root)

    res = collect.run(con, cfg)
    assert res["feed"]["status"] == "ok"
    assert res["feed"]["items"] == 2
    assert con.execute("SELECT count(*) FROM evidence").fetchone()[0] == 2

    res2 = collect.run(con, cfg)
    assert res2["feed"]["items"] == 2
    assert con.execute("SELECT count(*) FROM evidence").fetchone()[0] == 2  # 幂等
    assert con.execute("SELECT count(*) FROM fetch_log").fetchone()[0] == 2

    health = collect.health(con)
    assert health[0]["last_status"] == "ok"
    assert health[0]["evidence"] == 2


def test_collect_failure_isolated(tmp_root):
    root = make_root(tmp_root, {})
    (root / "data" / "feed.xml").write_text(RSS, encoding="utf-8")
    _with_sources(root, f'''
[sources.bad]
type="rss"
url="{(root / "data" / "missing.xml").as_uri()}"

[sources.good]
type="rss"
url="{(root / "data" / "feed.xml").as_uri()}"
''')
    cfg, con = open_db(root)
    res = collect.run(con, cfg)
    assert res["bad"]["status"] == "failed"
    assert res["good"]["status"] == "ok"
    row = con.execute("SELECT fail_streak,last_status FROM source WHERE id='bad'").fetchone()
    assert row["fail_streak"] == 1 and row["last_status"] == "failed"


def test_unknown_source_type(tmp_root):
    root = make_root(tmp_root, {})
    _with_sources(root, '\n[sources.weird]\ntype="nope"\n')
    cfg, con = open_db(root)
    res = collect.run(con, cfg)
    assert res["weird"]["status"] == "failed"
    assert "未知的源类型" in res["weird"]["error"]


def test_search_matches_content(tmp_root):
    root = make_root(tmp_root, {})
    (root / "data" / "feed.xml").write_text(RSS, encoding="utf-8")
    _with_sources(root, f'\n[sources.feed]\ntype="rss"\nurl="{(root / "data" / "feed.xml").as_uri()}"\n')
    cfg, con = open_db(root)
    collect.run(con, cfg)
    assert len(collect.search(con, cfg, "hello")) == 1
    assert collect.search(con, cfg, "不存在的词") == []
    assert collect.search(con, cfg, "") == collect.recent(con)


def test_repos_from_board(tmp_root):
    from eeeyse.acquire import collect as c
    board = {"top": [{"full_name": "a/one"}, {"full_name": "b/two"}],
             "growth": [{"full_name": "c/three"}]}
    p = tmp_root / "board.json"
    p.write_text(json.dumps(board), encoding="utf-8")
    repos = c._repos_from_board(str(p), 4)
    assert repos == ["a/one", "b/two", "c/three"]


def test_arxiv_and_huggingface_adapters(monkeypatch):
    arxiv = """<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'>
      <entry><id>https://arxiv.org/abs/1234.1</id><title> A paper </title><summary> abstract </summary>
      <published>2026-11-27T00:00:00Z</published><author><name>A</name></author></entry></feed>"""
    hf = json.dumps([{"paper": {"id": "1234.1", "title": "HF paper", "summary": "sum", "authors": [{"name": "A"}]},
                      "publishedAt": "2026-11-27T00:00:00Z"}])

    def fake(url, **kw):
        return 200, arxiv if "arxiv" in url else hf, "application/json"

    monkeypatch.setattr(sources, "_get", fake)
    a = sources.build("arxiv", "arxiv", {"q": "cat:cs.AI"}).fetch()[0]
    h = sources.build("hf", "huggingface", {}).fetch()[0]
    assert a.kind == "paper" and a.meta["channel"] == "arxiv" and a.meta["authors"] == ["A"]
    assert h.url.endswith("/1234.1") and h.meta["channel"] == "huggingface"
