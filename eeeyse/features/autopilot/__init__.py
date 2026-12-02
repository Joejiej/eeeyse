"""自动构建（L3，《工作任务自动构建-设计》）：任务确认后自动完成团队、模块、需求单、数据、试跑、上线，以及每日流水线。
公开接口如下，其他模块只能用这些（订阅与巡检由组装层登记）。"""
from eeeyse.features.autopilot.service import on_batch_accepted, on_workspace_confirmed, summary, tick

__all__ = ["on_batch_accepted", "on_workspace_confirmed", "summary", "tick"]
