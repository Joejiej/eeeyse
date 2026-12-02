"""适应度函数（《总体规划》§3.9，ADR-0003）：把架构约定写成测试，违反即失败。

- 依赖方向：import-linter（配置在 pyproject.toml）
- 函数内导入：数量只减不增，目标为 0
- 跨功能只经公开接口：只能 `from eeeyse.features import <功能>`
- 领域层纯净：`features/*/domain.py` 只依赖标准库、Pydantic 和领域事件
采集包（eeeyse/acquire/）由信息采集模块维护，不在扫描范围内。
"""
import ast
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "eeeyse"
LAZY_IMPORT_BASELINE = 0                   # v0.17.0 为 51；只减不增
OPTIONAL_DEPS = {"sqlite_vec"}             # 可选依赖可以在函数内导入（只在需要时加载）


def _modules():
    for p in sorted(PKG.rglob("*.py")):
        if "acquire" in p.relative_to(PKG).parts:
            continue
        yield p, ast.parse(p.read_text(encoding="utf-8"), str(p))


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node, node.module, [a.name for a in node.names]
        elif isinstance(node, ast.Import):
            for a in node.names:
                yield node, a.name, []


def test_dependency_contracts():
    exe = shutil.which("lint-imports", path=str(Path(sys.executable).parent)) or "lint-imports"
    r = subprocess.run([exe], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]


def test_no_function_level_imports():
    found = []
    for p, tree in _modules():
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(fn):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        names = [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
                        if all((n or "").split(".")[0] in OPTIONAL_DEPS for n in names):
                            continue
                        found.append(f"{p.relative_to(ROOT)}:{node.lineno}")
    assert len(found) <= LAZY_IMPORT_BASELINE, "函数内导入：\n" + "\n".join(found)


def test_features_only_use_public_interfaces():
    bad = []
    for p, tree in _modules():
        rel = p.relative_to(PKG).parts
        me = rel[1] if rel[0] == "features" and len(rel) > 2 else None
        if me is None:
            continue
        for node, mod, _names in _imports(tree):
            parts = mod.split(".")
            if parts[:2] != ["eeeyse", "features"]:
                continue
            if len(parts) == 2:                                   # from eeeyse.features import <功能>：公开接口
                continue
            if parts[2] != me:                                    # from eeeyse.features.<别的功能>[.<内部模块>] import ...
                bad.append(f"{'/'.join(rel)}:{node.lineno} 导入 {mod}")
    assert not bad, "跨功能调用必须经公开接口（from eeeyse.features import <功能>）：\n" + "\n".join(bad)


def test_domain_layer_is_pure():
    allowed_prefix = ("eeeyse.core.events",)
    third_party_ok = {"pydantic"}
    bad = []
    for p in PKG.glob("features/*/domain.py"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for node, mod, _ in _imports(tree):
            top = mod.split(".")[0]
            if mod.startswith(allowed_prefix) or top in sys.stdlib_module_names or top in third_party_ok or mod == "__future__":
                continue
            bad.append(f"{p.relative_to(ROOT)}:{node.lineno} 导入 {mod}")
    assert not bad, "领域层只能依赖标准库、Pydantic 和领域事件：\n" + "\n".join(bad)
