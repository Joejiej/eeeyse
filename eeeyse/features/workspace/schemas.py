"""工作任务：模型输出格式（主管起草的任务说明书）。"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from eeeyse.core.outputs import Out


class Entity(Out):
    name: str
    description: str


class DataNeed(Out):
    entity: str
    fields: list[str]
    frequency: str
    notes: str | None = None


class Report(Out):
    cadence: str
    depth: Literal["概览", "适中", "深入"]
    sections: list[str]


class ExpertPick(Out):
    mode: Literal["reuse", "hire"]
    expert_id: str | None = None
    title: str
    domain: str
    why: str
    responsibilities: list[str]


class Charter(Out):
    name: Annotated[str, Field(min_length=2, max_length=24)]
    summary: Annotated[str, Field(max_length=120)]
    goal: Annotated[str, Field(max_length=400)]
    uses: list[str]
    scope_in: list[str]
    scope_out: list[str]
    entities: Annotated[list[Entity], Field(min_length=1, max_length=5)]
    data_needs: Annotated[list[DataNeed], Field(min_length=1, max_length=6)]
    report: Report
    success: Annotated[list[str], Field(min_length=1, max_length=4)]
    expert: ExpertPick
    risks: list[str]
    open_questions: Annotated[list[str], Field(max_length=4)]
