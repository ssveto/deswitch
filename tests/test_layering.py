"""Layering rules that are easy to violate by accident.

`core` must stay standard-library only and Qt-free so the root helper works
under pkexec's reset environment; the helper must stay Qt-free for the same
reason. A grep would miss a dynamic import, so parse the AST.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "deswitch"
QT_PREFIXES = ("PySide6", "PyQt5", "PyQt6", "shiboken6")


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
    return modules


def python_files(package: str) -> list[Path]:
    return sorted((SOURCE / package).rglob("*.py"))


def test_core_and_helper_never_import_qt():
    for package in ("core", "helper"):
        files = python_files(package)
        assert files
        for path in files:
            for module in imported_modules(path):
                assert not module.startswith(QT_PREFIXES), f"{path}: {module}"


def test_core_does_not_import_helper_or_gui():
    for path in python_files("core"):
        for module in imported_modules(path):
            assert not module.startswith("deswitch.helper"), f"{path}: {module}"
            assert not module.startswith("deswitch.gui"), f"{path}: {module}"


def test_helper_does_not_import_gui():
    for path in python_files("helper"):
        for module in imported_modules(path):
            assert not module.startswith("deswitch.gui"), f"{path}: {module}"


def test_core_has_no_third_party_runtime_dependency():
    for path in python_files("core"):
        for module in imported_modules(path):
            if module == "deswitch" or module.startswith("deswitch."):
                continue
            root = module.split(".", 1)[0]
            assert root in sys.stdlib_module_names, f"{path}: {module}"
