"""专家日评：模型输出格式。"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from eeeyse.core.outputs import Out

Evidence = Annotated[list[str], Field(min_length=1, max_length=4)]


class ProjectReview(Out):
    project: str
    verdict: Literal["值得投入", "值得关注", "观望", "谨慎"]
    prospects: str
    flaws: str
    fit: str
    confidence: Literal["高", "中", "低"]
    evidence: Evidence
    change: str


class Combo(Out):
    projects: Annotated[list[str], Field(min_length=2, max_length=4)]
    combo: str
    enables: str
    caveats: str
    evidence: Evidence


class Insight(Out):
    title: str
    insight: str
    explain: str
    evidence: Evidence


class ForYou(Out):
    suggestion: str
    why_you: str
    effort: Literal["小", "中", "大"]
    evidence: Evidence


class DailyReview(Out):
    headline: Annotated[str, Field(min_length=4, max_length=80)]
    projects: Annotated[list[ProjectReview], Field(min_length=3, max_length=5)]
    combos: Annotated[list[Combo], Field(max_length=3)]
    insights: Annotated[list[Insight], Field(min_length=1, max_length=3)]
    for_you: Annotated[list[ForYou], Field(min_length=1, max_length=3)]
