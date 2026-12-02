"""工作任务（L3）：需求采集、说明书、团队与主责专家、任务状态。公开接口如下，其他模块只能用这些。"""
from eeeyse.features.workspace.service import (WorkspaceError, context_block, data_module, exists, expert_persona, get,
                                               has_data, register_view_extension)

__all__ = ["WorkspaceError", "context_block", "data_module", "exists", "expert_persona", "get", "has_data", "register_view_extension"]
