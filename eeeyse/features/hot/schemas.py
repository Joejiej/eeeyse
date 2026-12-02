"""领域热点：模型输出格式（聚类、话题卡、审校、专家点评）。"""
from __future__ import annotations

from typing import Literal

from eeeyse.core.outputs import Out


class Assign(Out):
    signal: str
    topic: str | None = None
    new_title: str | None = None
    relevance: float


class Cluster(Out):
    assign: list[Assign]


class Claim(Out):
    stated: str
    actual: str
    who: str
    method: str
    missing: str


class TopicCard(Out):
    topic: str
    title: str
    one_line: str
    what_happened: str
    why_matters: str
    claim: Claim
    evidence: list[str]


class TopicCards(Out):
    topics: list[TopicCard]


class TopicVerdict(Out):
    topic: str
    ok: bool
    issues: list[str]
    verify: Literal["ok", "disputed", "corrected"]


class TopicReview(Out):
    verdicts: list[TopicVerdict]


class Comment(Out):
    topic: str
    credibility: str
    meaning: str
    for_you: str


class HotComment(Out):
    headline: str
    comments: list[Comment]
