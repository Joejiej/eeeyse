"""画像（L3）：用户的兴趣、目标与偏好，分全局层与任务层。公开接口如下，其他模块只能用这些。"""
from eeeyse.features.profile.service import PROFILE_ROLES, get_layer, render, save_layer

__all__ = ["PROFILE_ROLES", "get_layer", "render", "save_layer"]
