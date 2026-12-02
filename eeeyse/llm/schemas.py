"""各类 Agent 任务的结构化输出 schema（与 prompts/ 中的 output_format 一致）。"""
from __future__ import annotations

_S = {"type": "string"}

CARD = {
    "type": "object",
    "required": ["tagline", "what", "highlights", "audience", "caution", "why_matters", "for_you", "learn"],
    "properties": {**{k: _S for k in ("tagline", "what", "audience", "caution", "why_matters", "for_you", "learn")},
                   "highlights": {"type": "array", "minItems": 3, "maxItems": 4, "items": _S}},
}

EXPERT_DRAFT_REVIEW = {
    "type": "object",
    "required": ["overall", "corrections", "emphasize", "deemphasize", "depth", "edits"],
    "properties": {
        "overall": _S,
        "corrections": {"type": "array", "items": {"type": "object", "required": ["field", "problem", "correct", "basis"],
                                                    "properties": {"field": _S, "problem": _S, "correct": _S, "basis": _S}}},
        "emphasize": {"type": "array", "items": {"type": "object", "required": ["section", "why", "how"],
                                                  "properties": {"section": _S, "why": _S, "how": _S}}},
        "deemphasize": {"type": "array", "items": {"type": "object", "required": ["section", "why", "action"],
                                                    "properties": {"section": _S, "why": _S,
                                                                   "action": {"type": "string", "enum": ["shorten", "drop"]}}}},
        "depth": {"type": "object", "required": ["current", "target", "reason"],
                  "properties": {"current": {"type": "string", "enum": ["too_basic", "right", "too_advanced"]},
                                 "target": {"type": "string", "enum": ["概览", "适中", "深入"]},
                                 "skip_explaining": {"type": "array", "items": _S},
                                 "add_detail_on": {"type": "array", "items": _S}, "reason": _S}},
        "edits": {"type": "array", "items": {"type": "object", "required": ["field", "change", "suggestion", "basis"],
                                              "properties": {"field": _S, "change": {"type": "string", "enum": ["add", "cut", "rewrite"]},
                                                             "suggestion": _S, "basis": _S}}},
    },
}
