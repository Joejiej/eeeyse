"""自动构建：模型输出格式（模块定义、分类、速读卡、审校、聘用专家）。"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, create_model

from eeeyse.core.outputs import Out

CardField = Literal["tagline", "what", "highlights", "why_matters", "audience", "caution"]


class EntityMap(Out):
    name: str
    key: str
    title: str
    url: str
    summary: str
    time: str


class FieldDef(Out):
    name: str
    type: Literal["string", "text", "int", "float", "url", "datetime", "string[]"]
    required: bool
    desc: str


class Metric(Out):
    name: str
    label: str
    unit: str | None = None


class Category(Out):
    id: str
    label: str
    desc: str


class Attachment(Out):
    name: str
    label: str
    max_kb: int


class Checks(Out):
    min_items: int
    max_drop_pct: int


class CardsConf(Out):
    fields: Annotated[list[CardField], Field(min_length=2)]


class Cadence(Out):
    freq: Literal["daily", "weekdays", "weekly"]
    at: str


class ModuleSpec(Out):
    kind: Literal["ranked", "stream"]
    name: Annotated[str, Field(max_length=40)]
    entity: EntityMap
    fields: Annotated[list[FieldDef], Field(min_length=3, max_length=16)]
    metrics: Annotated[list[Metric], Field(max_length=4)]
    categories: Annotated[list[Category], Field(min_length=2, max_length=6)]
    attachments: Annotated[list[Attachment], Field(max_length=3)]
    checks: Checks
    cards: CardsConf
    cadence: Cadence
    rationale: Annotated[str, Field(max_length=600)]


class Classified(Out):
    key: str
    category: str
    relevance: float
    reason: str


class Classify(Out):
    items: list[Classified]


class CardVerdict(Out):
    key: str
    ok: bool
    issues: list[str]


class ReviewCards(Out):
    verdicts: list[CardVerdict]


def cards_model(fields: list[str]) -> type[Out]:
    """速读卡的输出格式随模块定义的卡片字段变化。"""
    spec: dict = {"key": (str, ...), "sources": (list[str] | None, None)}
    for f in fields:
        spec[f] = (Annotated[list[str], Field(min_length=1, max_length=4)], ...) if f == "highlights" else (str, ...)
    card = create_model("Card", __base__=Out, **spec)
    return create_model("Cards", __base__=Out, cards=(list[card], ...))


class JobDescription(Out):
    title: str
    domain: str
    responsibilities: Annotated[list[str], Field(min_length=3, max_length=6)]
    typical_questions: Annotated[list[str], Field(min_length=2, max_length=5)]
    out_of_scope: Annotated[list[str], Field(max_length=4)]
    style: str


class CandidateReply(Out):
    understanding: str
    boundary_questions: Annotated[list[str], Field(max_length=3)]
    additions: Annotated[list[str], Field(max_length=3)]
    first_focus: Annotated[list[str], Field(max_length=4)]


class Skill(Out):
    name: str
    desc: str


class HireFinal(Out):
    job: JobDescription
    decisions: Annotated[list[str], Field(max_length=4)]
    persona: Annotated[str, Field(min_length=200, max_length=2400)]
    skills: Annotated[list[Skill], Field(min_length=3, max_length=6)]
