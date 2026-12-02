"""生成式概览：模型输出格式（主管编排的页面）。"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from eeeyse.core.genui import Block
from eeeyse.core.outputs import Out


class Section(Out):
    title: Annotated[str, Field(max_length=40)]
    size: Literal["wide", "half", "third"]
    blocks: Annotated[list[Block], Field(min_length=1, max_length=4)]


class HomePage(Out):
    headline: Annotated[str, Field(min_length=2, max_length=60)]
    lead: Annotated[str, Field(max_length=400)]
    sections: Annotated[list[Section], Field(min_length=2, max_length=7)]
