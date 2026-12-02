"""兼容别名：`eeeyse.config` 即 `eeeyse.core.config`（同一个模块对象）。

采集包（`eeeyse/acquire/`）与其测试仍按旧路径导入；采集任务迁移到新路径后删除本文件（《v0.18-架构整理》§3.3）。
"""
import sys

from eeeyse.core import config as _m

sys.modules[__name__] = _m
