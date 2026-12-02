"""模型输出格式的基础（L0，ADR-0015）：Pydantic 基类与「模型 → 提示词用的 JSON Schema 子集」转换。

转换结果只含 type / enum / required / properties / minItems / maxItems / items / minLength / maxLength，
键顺序与原先手写的 schema 一致，所以提示词里的 <output_contract> 不变；模型层 runner 也按这个子集校验。
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Out(BaseModel):
    """模型输出的基类：未声明的字段保留（组件等自由结构），但不出现在提示词的 schema 里。"""
    model_config = ConfigDict(extra="allow")


_ORDER = ("type", "enum", "required", "properties", "minItems", "maxItems", "items", "minLength", "maxLength")


def _clean(node: dict, defs: dict) -> dict:
    if "$ref" in node:
        return _clean(defs[node["$ref"].rsplit("/", 1)[-1]], defs)
    if "anyOf" in node:                                       # Optional[X] → X（不列入 required）
        alts = [a for a in node["anyOf"] if a.get("type") != "null"]
        if len(alts) == 1:
            return _clean(alts[0], defs)
    out: dict = {}
    for k in _ORDER:
        if k not in node:
            continue
        v = node[k]
        if k == "properties":
            v = {name: _clean(sub, defs) for name, sub in v.items()}
        elif k == "items":
            v = _clean(v, defs)
            if not v:                                         # list[Any]：不限定元素
                continue
        out[k] = v
    return out


def wire_schema(model: type[BaseModel]) -> dict:
    s = model.model_json_schema()
    return _clean(s, s.get("$defs", {}))
