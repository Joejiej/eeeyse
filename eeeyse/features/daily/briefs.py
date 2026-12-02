"""1 号任务的项目速读：给外部日报项目（GitHub AI 日报原型）的自动速读与原始描述译文提供模型调用。

- 只依据调用方给的 README 摘录与 GitHub 原始描述写作，不联网、不读日报项目的文件。
- 编辑写、审校核对；格式与数字的最终把关在日报项目的 check_summaries 规则里（调用方负责）。
- 命令行入口：`eeeyse brief`（stdin 进 JSON、stdout 出 JSON），供日报项目的 scripts/auto_summaries.py 调用。
"""
from __future__ import annotations

import json
import sqlite3
from typing import Annotated

from pydantic import Field

from eeeyse.core.outputs import Out
from eeeyse.data.sources.github.cards import MODULE
from eeeyse.llm import call

README_LIMIT = 12000


class BriefError(RuntimeError):
    pass


class BriefLang(Out):
    tagline: str
    what: str
    highlights: Annotated[list[str], Field(min_length=3, max_length=4)]
    audience: str
    caution: str


class Brief(Out):
    zh: BriefLang
    en: BriefLang


class BriefReview(Out):
    ok: bool
    issues: list[str]


class Translation(Out):
    zh: str


BRIEF_SYSTEM = """<repo_brief_task>
Write a speed-read card for one GitHub repository, for a daily report read by Chinese developers. Write it twice: zh (Chinese) and en (English), with the same facts.
Fields: tagline (one sentence: what it is), what (1–3 sentences: what it does and how), highlights (3–4 concrete capabilities or facts), audience (who it is for), caution (prerequisites, limits, costs, licence or risks a reader should know).
</repo_brief_task>
<rules>
- Use only <readme> and <description>. Do not add facts, opinions, rankings or comparisons that are not there.
- Every number must appear in <readme> exactly (Chinese may write 万 / 亿 for the same value). If unsure, leave the number out.
- Neutral wording; no hype words such as 革命性, 最强, game-changing.
- No field may end with an ellipsis. Plain text, no Markdown.
- Keep names, commands, model names and versions as written.
- If <fix_errors> is present, your previous card was rejected for these reasons: fix all of them.
Output JSON only.
</rules>"""

REVIEW_SYSTEM = """<repo_brief_review_task>
Check the card in <card> against <readme>. ok=false if any claim or number is not supported by the README excerpt, a number is changed, the card overstates the README, or zh and en state different facts. List each problem briefly in Chinese in issues. Output JSON only.
</repo_brief_review_task>"""

TRANSLATE_SYSTEM = """<desc_translate_task>
Translate the GitHub repository description in <description> into Chinese. Translate faithfully: do not expand, explain or add anything. Keep every number, name, version and command exactly as in the original. Output JSON only: {"zh": "..."}.
</desc_translate_task>"""


def _ctx(item: dict) -> str:
    rd = (item.get("readme") or "")[:README_LIMIT]
    parts = [f"<repository>{item['name']}</repository>", f"<description>\n{item.get('description') or ''}\n</description>"]
    if rd:
        parts.append(f"<readme>\n{rd}\n</readme>")
    if item.get("errors"):
        parts.append("<fix_errors>\n- " + "\n- ".join(item["errors"]) + "\n</fix_errors>")
    return "\n\n".join(parts)


def write_brief(con: sqlite3.Connection, item: dict, *, run=None) -> dict:
    """编辑起草中英速读，审校核对。返回 {name, ok, zh, en, review}；审校不通过时 ok=False 并给出 issues。"""
    if not (item.get("readme") or "").strip():
        raise BriefError(f"{item['name']} 没有 README 摘录，不能写速读")
    ctx = _ctx(item)
    card = call.ask(con, "editor", ctx + "\n\n<your_turn>\nWrite the card now.\n</your_turn>", output=Brief, system=BRIEF_SYSTEM,
                    purpose="repo_brief", module=MODULE, max_tokens=2500, timeout=180, run=run, error=BriefError, fail="速读没有写成").data
    rv = call.ask(con, "reviewer", ctx + "\n\n<card>\n" + json.dumps(card, ensure_ascii=False) + "\n</card>\n\n<your_turn>\nReview the card.\n</your_turn>",
                  output=BriefReview, system=REVIEW_SYSTEM, purpose="repo_brief_review", module=MODULE, max_tokens=800, timeout=120,
                  run=run, error=BriefError, fail="审校没有完成").data
    return {"name": item["name"], "ok": bool(rv.get("ok")), "zh": card["zh"], "en": card["en"], "review": rv}


def translate(con: sqlite3.Connection, item: dict, *, run=None) -> dict:
    """GitHub 原始描述的中文译文。返回 {name, ok, zh}。"""
    data = call.ask(con, "editor", _ctx({"name": item["name"], "description": item.get("description")}) +
                    "\n\n<your_turn>\nTranslate now.\n</your_turn>", output=Translation, system=TRANSLATE_SYSTEM,
                    purpose="desc_translate", module=MODULE, max_tokens=600, timeout=90, run=run, error=BriefError, fail="译文没有写成").data
    return {"name": item["name"], "ok": bool(data.get("zh", "").strip()), "zh": data.get("zh", "").strip()}


def run_batch(con: sqlite3.Connection, payload: dict, *, run=None) -> dict:
    """payload: {"mode": "brief" | "translate", "items": [{name, description, readme?, errors?}]}"""
    mode = payload.get("mode")
    fn = {"brief": write_brief, "translate": translate}.get(mode)
    if fn is None:
        raise BriefError("mode 只能是 brief 或 translate")
    out = []
    for item in payload.get("items") or []:
        try:
            out.append(fn(con, item, run=run))
        except BriefError as e:
            out.append({"name": item.get("name"), "ok": False, "error": str(e)})
    return {"mode": mode, "results": out}
