"""研讨室：模型输出格式（专家回答与试验方案、报告、审校）。"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from eeeyse.core.genui import Blocks
from eeeyse.core.outputs import Out


class Plan(Out):
    title: str
    hypothesis: str
    tier: Literal["A", "B"]
    tool: Literal["compare", "series", "filter", "category_stats"] | None = None
    params: dict | None = None
    code: str | None = None
    data: list[str]
    steps: list[str]
    est_seconds: int
    writes_files: bool | None = None


class RoomReply(Blocks):
    experiment: Plan | None = None
    suggest_report: bool


class RanExperiment(Out):
    id: int
    title: str
    finding: str


class Finding(Out):
    claim: str
    evidence: list[str]
    confidence: Literal["高", "中", "低"]


class Report(Out):
    title: str
    question: str
    summary: str
    background: str
    method: str
    experiments: list[RanExperiment]
    findings: Annotated[list[Finding], Field(min_length=1, max_length=8)]
    conclusion: str
    limitations: list[str]
    next_steps: list[str]


class FindingVerdict(Out):
    index: int
    ok: bool
    issues: list[str]


class ReportReview(Out):
    verdicts: list[FindingVerdict]
    overall: str
