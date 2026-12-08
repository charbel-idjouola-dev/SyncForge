"""Layer rules, checked on the source code itself (demonstration A of J01).

* ``domain`` depends on nothing else in SyncForge.
* ``application`` may use ``domain`` only.
* ``engines`` may use ``domain`` and ``application``.
* None of these three layers may import Qt, SQLite, Windows APIs or the real
  file system modules: they must run and be tested anywhere.
"""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import syncforge

PACKAGE_ROOT = Path(syncforge.__file__).parent

ALLOWED_INTERNAL = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "engines": {"domain", "application", "engines"},
}
FORBIDDEN_EXTERNAL = {"PySide6", "sqlite3", "win32api", "win32file", "pywintypes", "os", "shutil"}


def imported_modules(source: Path) -> set[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def layer_files(layer: str) -> list[Path]:
    return sorted((PACKAGE_ROOT / layer).rglob("*.py"))


@pytest.mark.parametrize("layer", sorted(ALLOWED_INTERNAL))
def test_layer_dependencies(layer: str) -> None:
    violations: list[str] = []
    for source in layer_files(layer):
        for module in imported_modules(source):
            parts = module.split(".")
            if parts[0] == "syncforge" and len(parts) > 1:
                if parts[1] not in ALLOWED_INTERNAL[layer]:
                    violations.append(f"{source.relative_to(PACKAGE_ROOT)} imports {module}")
            elif parts[0] in FORBIDDEN_EXTERNAL:
                violations.append(f"{source.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []


def test_core_layers_load_without_platform_modules() -> None:
    """Importing every core module at runtime pulls in no forbidden module."""
    modules = [
        ".".join(("syncforge", *path.relative_to(PACKAGE_ROOT).with_suffix("").parts))
        for layer in ALLOWED_INTERNAL
        for path in layer_files(layer)
    ]
    modules = [m.removesuffix(".__init__") for m in modules]
    code = (
        "import importlib, sys\n"
        f"for name in {modules!r}: importlib.import_module(name)\n"
        "bad = [m for m in ('PySide6', 'sqlite3', 'win32api', 'pywintypes') if m in sys.modules]\n"
        "bad += [m for m in sys.modules if m.startswith(('syncforge.infrastructure',"
        " 'syncforge.interfaces'))]\n"
        "print(bad)\n"
        "raise SystemExit(1 if bad else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
