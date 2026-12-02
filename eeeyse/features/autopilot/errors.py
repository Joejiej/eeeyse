"""自动构建的步骤错误（service 与 pipeline 共用，避免两者互相导入）。"""
from __future__ import annotations


class StepError(RuntimeError):
    def __init__(self, msg: str, retry: bool = True):
        super().__init__(msg)
        self.retry = retry
