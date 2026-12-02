"""领域热点（L3，《领域热点-设计》）：话题聚类、热度、核实、每日简报。公开接口如下，其他模块只能用这些。"""
from eeeyse.features.hot.service import context_text, on_signals_accepted, set_default_sources, tick

__all__ = ["context_text", "on_signals_accepted", "set_default_sources", "tick"]
