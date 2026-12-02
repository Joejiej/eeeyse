"""源适配器：把不同形态的外部信息统一成 Item。

新增一类源 = 写一个 Adapter 子类 + 在 REGISTRY 里登记一行；采集器与存储层不用改。
"""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.request import url2pathname
from dataclasses import dataclass, field

UA = "eeeyse/0.2 (personal information assistant)"
ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass
class Item:
    kind: str
    url: str
    title: str
    content: str
    confidence: str = "medium"
    ttl_days: int = 30
    license: str = ""
    http_status: int = 200
    content_type: str = "text/markdown"
    meta: dict = field(default_factory=dict)


def _get(url: str, timeout: float = 20, headers: dict | None = None) -> tuple[int, str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "text/html,application/xhtml+xml,"
                                                         "application/json;q=0.9,*/*;q=0.8",
                                               **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        ctype = r.headers.get("content-type", "")
        return r.status, raw.decode("utf-8", "ignore"), ctype


def _text_of(markup: str) -> str:
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", markup)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\r\f\v]+", " ", s).strip()


def _iso(value: str | None) -> str | None:
    """把 RSS/Atom 的常见时间保留为 ISO 字符串；无法解析时返回原值。"""
    if not value:
        return None
    value = value.strip()
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, OverflowError):
        return value


class Adapter:
    type_name = "base"

    def __init__(self, source_id: str, cfg: dict):
        self.id = source_id
        self.cfg = cfg

    def fetch(self) -> list[Item]:
        raise NotImplementedError


class HttpPage(Adapter):
    """单页 → 正文证据。适合博客、changelog、文档页。"""

    type_name = "http"

    def fetch(self) -> list[Item]:
        url = self.cfg["url"]
        status, body, ctype = _get(url)
        title = ""
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
        if m:
            title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
        text = _text_of(body) if "html" in ctype or "<html" in body[:2000].lower() else body
        return [Item(kind=self.cfg.get("item_kind", "page"), url=url, title=title or url, content=text,
                     confidence="medium", ttl_days=int(self.cfg.get("ttl_days", 7)),
                     content_type="text/plain", meta={"channel": self.cfg.get("channel"),
                                                       "tier": self.cfg.get("tier"),
                                                       "source_name": self.cfg.get("source_name")})]


class RssFeed(Adapter):
    """RSS / Atom → 每条一个证据。"""

    type_name = "rss"

    def _read(self, url: str) -> str:
        if url.startswith("file://") or Path(url).is_absolute():
            path = url2pathname(urllib.parse.urlparse(url).path) if url.startswith("file://") else url
            with open(path, "rb") as f:
                return f.read().decode("utf-8", "ignore")
        return _get(url)[1]

    def fetch(self) -> list[Item]:
        root = ET.fromstring(self._read(self.cfg["url"]))
        limit = int(self.cfg.get("limit", 20))
        nodes = root.findall(".//item") or root.findall(f".//{ATOM}entry")
        out = []
        for el in nodes[:limit]:
            if el.tag == f"{ATOM}entry":
                title = (el.findtext(f"{ATOM}title") or "").strip()
                link = next((ln.get("href", "") for ln in el.findall(f"{ATOM}link")), "")
                body = (el.findtext(f"{ATOM}summary") or "") + " " + (el.findtext(f"{ATOM}content") or "")
                published = el.findtext(f"{ATOM}published") or el.findtext(f"{ATOM}updated")
            else:
                title = (el.findtext("title") or "").strip()
                link = (el.findtext("link") or "").strip()
                body = el.findtext("description") or ""
                published = el.findtext("pubDate") or el.findtext("published")
            if not title or not link:
                continue
            out.append(Item(kind=self.cfg.get("item_kind", "article"), url=link, title=title,
                            content=_text_of(body)[:20000], confidence="medium",
                            ttl_days=int(self.cfg.get("ttl_days", 7)),
                            meta={"published": _iso(published), "channel": self.cfg.get("channel"),
                                  "tier": self.cfg.get("tier"), "source_name": self.cfg.get("source_name")}))
        return out


class Arxiv(Adapter):
    """arXiv Atom API → 论文证据。"""

    type_name = "arxiv"

    def fetch(self) -> list[Item]:
        q = self.cfg.get("q") or self.cfg.get("search_query") or "cat:cs.AI"
        params = {"search_query": q, "start": str(int(self.cfg.get("start", 0))),
                  "max_results": str(int(self.cfg.get("limit", 20))),
                  "sortBy": self.cfg.get("sort_by", "submittedDate"),
                  "sortOrder": self.cfg.get("sort_order", "descending")}
        url = self.cfg.get("url") or "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
        root = ET.fromstring(_get(url, headers={"Accept": "application/atom+xml"})[1])
        out = []
        for el in root.findall(f".//{ATOM}entry"):
            ident = (el.findtext(f"{ATOM}id") or "").strip()
            title = re.sub(r"\s+", " ", el.findtext(f"{ATOM}title") or "").strip()
            summary = re.sub(r"\s+", " ", el.findtext(f"{ATOM}summary") or "").strip()
            if not ident or not title:
                continue
            authors = [a.findtext(f"{ATOM}name") or "" for a in el.findall(f"{ATOM}author")]
            out.append(Item(kind="paper", url=ident, title=title, content=summary[:20000], confidence="high",
                            ttl_days=int(self.cfg.get("ttl_days", 30)), meta={
                                "published": _iso(el.findtext(f"{ATOM}published")),
                                "updated": _iso(el.findtext(f"{ATOM}updated")), "authors": authors[:30],
                                "categories": [x.get("term") for x in el.findall(f"{ATOM}category") if x.get("term")],
                                "channel": self.cfg.get("channel", "arxiv"), "tier": self.cfg.get("tier", 1),
                            }))
        return out


class OpenReview(Adapter):
    """OpenReview API 的轻量 JSON 适配器。"""

    type_name = "openreview"

    def fetch(self) -> list[Item]:
        url = self.cfg.get("url") or "https://api2.openreview.net/notes?limit=" + str(int(self.cfg.get("limit", 20)))
        _, body, _ = _get(url, headers={"Accept": "application/json"})
        data = json.loads(body)
        notes = data.get("notes", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out = []
        for note in notes[:int(self.cfg.get("limit", 20))]:
            content = note.get("content") or {}

            def val(name: str, default="", content=content, note=note):
                v = content.get(name, note.get(name, default))
                return v.get("value", default) if isinstance(v, dict) else v

            ident = note.get("id") or note.get("forum")
            title = str(val("title") or "").strip()
            if not ident or not title:
                continue
            link = note.get("_url") or f"https://openreview.net/forum?id={ident}"
            abstract = str(val("abstract") or val("summary") or "").strip()
            out.append(Item(kind="paper", url=link, title=title, content=abstract[:20000], confidence="high",
                            ttl_days=int(self.cfg.get("ttl_days", 30)), meta={
                                "id": ident, "authors": val("authors", []),
                                "published": _iso(str(val("publication_date") or val("cdate") or "")),
                                "venue": val("venue"), "channel": self.cfg.get("channel", "openreview"),
                                "tier": self.cfg.get("tier", 1),
                            }))
        return out


class HuggingFace(Adapter):
    """Hugging Face Daily Papers API → 论文信号。"""

    type_name = "huggingface"

    def fetch(self) -> list[Item]:
        url = self.cfg.get("url") or f"https://huggingface.co/api/daily_papers?limit={int(self.cfg.get('limit', 20))}"
        data = json.loads(_get(url, headers={"Accept": "application/json"})[1])
        out = []
        for row in data[:int(self.cfg.get("limit", 20))] if isinstance(data, list) else []:
            paper = row.get("paper") or row
            ident = paper.get("id") or paper.get("paperId")
            title = str(paper.get("title") or "").strip()
            if not ident or not title:
                continue
            link = f"https://huggingface.co/papers/{ident}"
            abstract = str(paper.get("summary") or paper.get("abstract") or "").strip()
            out.append(Item(kind="paper", url=link, title=title, content=abstract[:20000], confidence="high",
                            ttl_days=int(self.cfg.get("ttl_days", 14)), meta={
                                "paper_id": ident, "published": _iso(str(row.get("publishedAt") or paper.get("publishedAt") or "")),
                                "authors": [a.get("name", "") for a in (paper.get("authors") or []) if isinstance(a, dict)][:30],
                                "channel": self.cfg.get("channel", "huggingface"), "tier": self.cfg.get("tier", 1),
                            }))
        return out


class RedditJson(Adapter):
    """Reddit 公共 JSON 列表适配器；subreddit 和 limit 由配置提供。"""

    type_name = "reddit"

    def fetch(self) -> list[Item]:
        sub = str(self.cfg.get("subreddit", "MachineLearning")).strip().lstrip("r/")
        url = self.cfg.get("url") or f"https://www.reddit.com/r/{urllib.parse.quote(sub)}/new.json?limit={int(self.cfg.get('limit', 20))}"
        data = json.loads(_get(url, headers={"Accept": "application/json"})[1])
        children = ((data.get("data") or {}).get("children") or [])
        out = []
        for child in children[:int(self.cfg.get("limit", 20))]:
            d = child.get("data") or {}
            permalink = d.get("permalink")
            if not d.get("title") or not permalink:
                continue
            link = "https://www.reddit.com" + permalink
            out.append(Item(kind="community", url=link, title=d["title"], content=(d.get("selftext") or "")[:20000],
                            confidence="medium", ttl_days=int(self.cfg.get("ttl_days", 7)), meta={
                                "published": d.get("created_utc"), "subreddit": d.get("subreddit"),
                                "score": d.get("score"), "comments": d.get("num_comments"),
                                "channel": self.cfg.get("channel", "reddit"), "tier": self.cfg.get("tier", 3),
                            }))
        return out


class GithubReleases(Adapter):
    """仓库 → 最近若干 release。用于给日报项目补「最近发布了什么」。"""

    type_name = "github_releases"

    def fetch(self) -> list[Item]:
        repos = self.cfg.get("repos") or []
        per = int(self.cfg.get("per_repo", 2))
        out = []
        for repo in repos:
            url = f"https://api.github.com/repos/{repo}/releases?per_page={per}"
            try:
                status, body, _ = _get(url, headers={"Accept": "application/vnd.github+json"})
            except Exception as exc:  # 404 / 限额：跳过这个仓库，不影响其它
                out.append(Item(kind="release", url=f"https://github.com/{repo}/releases",
                                title=f"{repo}（取不到）", content=f"抓取失败：{exc}",
                                confidence="low", ttl_days=1, http_status=0,
                                meta={"repo": repo, "error": str(exc)}))
                continue
            try:
                releases = json.loads(body)
            except json.JSONDecodeError:
                releases = []
            if not isinstance(releases, list):
                releases = []
            for rel in releases[:per]:
                tag = rel.get("tag_name") or rel.get("name") or ""
                note = (rel.get("name") or "") + "\n\n" + (rel.get("body") or "")
                out.append(Item(
                    kind="release", url=rel.get("html_url") or f"https://github.com/{repo}/releases",
                    title=f"{repo} {tag}".strip(),
                    content=note.strip()[:20000], confidence="high",
                    ttl_days=int(self.cfg.get("ttl_days", 30)),
                    meta={"repo": repo, "tag": tag, "published_at": rel.get("published_at"),
                          "prerelease": rel.get("prerelease"), "published": rel.get("published_at"),
                          "channel": self.cfg.get("channel", "github"), "tier": self.cfg.get("tier", 4),
                          "source_name": self.cfg.get("source_name", "GitHub")},
                ))
        return out


REGISTRY = {c.type_name: c for c in (HttpPage, RssFeed, GithubReleases, Arxiv, OpenReview, HuggingFace, RedditJson)}


def build(source_id: str, stype: str, cfg: dict) -> Adapter:
    cls = REGISTRY.get(stype)
    if not cls:
        raise ValueError(f"未知的源类型 {stype}（可用：{', '.join(REGISTRY)}）")
    return cls(source_id, cfg)
