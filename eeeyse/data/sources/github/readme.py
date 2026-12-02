"""README 摘录渲染（移植自 GitHub AI 日报的 readme_render.py，逻辑一致）。

- 只读数据来源目录里已有的本地 README 摘录（由日报项目准备，最多约 12 KB），不发网络请求；
- 不放行任何原始 HTML：所有文本先转义，链接只保留 http(s) / mailto，仓库内相对链接改指向 GitHub。
"""
from __future__ import annotations

import html
import re
from pathlib import Path

NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def slug(name: str) -> str:
    return name.replace("/", "__", 1)


def path(readmes_dir: Path, name: str) -> Path | None:
    """仓库名 → README 摘录路径；名字不合法（防路径穿越）时返回 None。"""
    if not NAME.match(name or "") or ".." in name:
        return None
    return Path(readmes_dir) / (slug(name) + ".md")


def has(readmes_dir: Path, name: str) -> bool:
    p = path(readmes_dir, name)
    return bool(p and p.is_file())


def load(readmes_dir: Path, name: str) -> dict | None:
    p = path(readmes_dir, name)
    if not p or not p.is_file():
        return None
    md = p.read_text(encoding="utf-8", errors="replace")
    return {"name": name, "html": render_md(md, name), "chars": len(md)}


# ---------------------------------------------------------------- inline

LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
CODE = re.compile(r"`([^`]+)`")
BOLD = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__")
URL = re.compile(r"(?<![\"'=>])\bhttps?://[^\s<>()\"']+[^\s<>()\"'.,;:!?]")


def safe_href(url: str, repo: str) -> str | None:
    u = html.unescape(url).strip()
    if u.startswith(("http://", "https://", "mailto:")):
        return u
    if u.startswith("#") or not u:
        return None
    if u.startswith("//") or ":" in u.split("/")[0]:
        return None  # 其它协议一律丢弃
    u = u.lstrip("./")
    return f"https://github.com/{repo}/blob/HEAD/{u}"


def inline(text: str, repo: str) -> str:
    """转义 + 少量 Markdown 行内语法。占位符保护代码与链接，避免二次处理。"""
    text = html.unescape(text)
    keep: list[str] = []

    def stash(s: str) -> str:
        keep.append(s)
        return f"\x00{len(keep) - 1}\x00"

    text = CODE.sub(lambda m: stash(f"<code>{html.escape(m.group(1))}</code>"), text)

    def link(m):
        if not m.group(1).strip():
            return ""  # 清洗后剩下的空徽章链接 [](url)，直接丢掉
        label = m.group(1)
        href = safe_href(m.group(2), repo)
        lab = html.escape(label)
        if not href:
            return stash(lab)
        return stash(f'<a href="{html.escape(href)}" target="_blank" rel="noopener noreferrer">{lab}</a>')

    text = LINK.sub(link, text)
    text = URL.sub(lambda m: stash(f'<a href="{html.escape(m.group(0))}" target="_blank" rel="noopener noreferrer">'
                                   f'{html.escape(m.group(0))}</a>'), text)
    text = html.escape(text, quote=False)
    text = BOLD.sub(lambda m: f"<strong>{m.group(1) or m.group(2)}</strong>", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], text)


# ---------------------------------------------------------------- blocks

def render_md(md: str, repo: str) -> str:
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i = 0
    para: list[str] = []
    lst: list[tuple[str, str]] = []   # (tag, html)

    def flush_para():
        if para:
            out.append("<p>" + inline(" ".join(x.strip() for x in para), repo) + "</p>")
            para.clear()

    def flush_list():
        if lst:
            tag = lst[0][0]
            out.append(f"<{tag}>" + "".join(f"<li>{h}</li>" for _, h in lst) + f"</{tag}>")
            lst.clear()

    def flush():
        flush_para()
        flush_list()

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```") or s.startswith("~~~"):
            flush()
            fence = s[:3]
            lang = s[3:].strip()
            buf = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence):
                buf.append(lines[i])
                i += 1
            i += 1
            cls = f' data-lang="{html.escape(lang)}"' if lang else ""
            out.append(f"<pre{cls}><code>{html.escape(html.unescape(chr(10).join(buf)))}</code></pre>")
            continue
        if not s:
            flush()
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            flush()
            lvl = len(m.group(1))
            out.append(f"<h{lvl}>{inline(m.group(2).strip('# '), repo)}</h{lvl}>")
            i += 1
            continue
        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", s):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{2,}", lines[i + 1].strip()):
            flush()
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            head, body = rows[0], rows[2:]
            t = "<table><thead><tr>" + "".join(f"<th>{inline(c, repo)}</th>" for c in head) + "</tr></thead><tbody>"
            t += "".join("<tr>" + "".join(f"<td>{inline(c, repo)}</td>" for c in r) + "</tr>" for r in body)
            out.append(f'<div class="tw">{t}</tbody></table></div>')
            continue
        if s.startswith(">"):
            flush()
            buf = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip())
                i += 1
            out.append("<blockquote>" + inline(" ".join(b for b in buf if b), repo) + "</blockquote>")
            continue
        m = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", ln)
        if m:
            flush_para()
            tag = "ol" if m.group(2)[0].isdigit() else "ul"
            if lst and lst[0][0] != tag:
                flush_list()
            depth = len(m.group(1).expandtabs(2)) // 2
            item = inline(m.group(3), repo)
            if depth:
                item = f'<span class="sub" style="--d:{min(depth, 4)}">{item}</span>'
            lst.append((tag, item))
            i += 1
            continue
        flush_list()
        para.append(ln)
        i += 1
    flush()
    return "\n".join(out)
