"""研讨室（L3，《研讨室-设计》）：用户与主责专家围绕一个专项讨论、试验、出报告。公开接口如下，其他模块只能用这些。"""
from eeeyse.features.rooms.sandbox import available as sandbox_available
from eeeyse.features.rooms.service import RoomError, add_text, create, get, pin_item

__all__ = ["RoomError", "add_text", "create", "get", "pin_item", "sandbox_available"]
