"""The design's rules that code can check (`docs/DESIGN.md`, *Structural enforcement*).

    python tools/checks/structure.py <repository>

Backends are found by their entry point rather than listed, so a new one is covered from its first
commit and needs no change here.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BACKEND_GROUP = "zxanner.backends"
#: Image processing has no place in the device layer or in a backend.
IMAGING = {"PIL", "cv2", "numpy", "pikepdf", "skimage"}
WEB = {"fastapi", "starlette", "uvicorn"}
#: What each layer may not import, beside every backend.
LAYERS = {
    "zxanner_device": {"zxanner_core", "zxanner_service", "zxanner_cli", *IMAGING, *WEB},
    "zxanner_core": {"zxanner_service", "zxanner_cli", "httpx", *WEB},
    "zxanner_service": {"zxanner_cli"},
    "zxanner_cli": set(),
}
BACKEND_FORBIDS = {"zxanner_core", "zxanner_service", "zxanner_cli", *IMAGING, *WEB}
#: The parts that must not know a vendor. Backends and `devices/` may.
VENDOR_FREE = (
    "packages/zxanner-device",
    "packages/zxanner-core",
    "packages/zxanner-service",
    "packages/zxanner-cli",
    "ui/src",
)
SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".toml", ".yaml", ".json"}


@dataclass(frozen=True)
class Package:
    folder: Path
    project: dict[str, Any]

    @property
    def module(self) -> str:
        return str(self.project["name"]).replace("-", "_")

    @property
    def is_backend(self) -> bool:
        return BACKEND_GROUP in self.project.get("entry-points", {})

    def sources(self) -> Iterator[Path]:
        yield from sorted((self.folder / self.module).rglob("*.py"))


def packages(root: Path) -> list[Package]:
    found = sorted((root / "packages").glob("*/pyproject.toml"))
    return [Package(p.parent, tomllib.loads(p.read_text())["project"]) for p in found]


def check_layering(root: Path) -> Iterator[str]:
    every = packages(root)
    backends = {p.module for p in every if p.is_backend}
    for package in every:
        if package.is_backend:
            forbidden = BACKEND_FORBIDS | (backends - {package.module})
        elif package.module in LAYERS:
            forbidden = LAYERS[package.module] | backends
        else:
            yield f"{package.folder.name}: in no layer; add it to LAYERS in tools/checks/structure.py"
            continue
        for path in package.sources():
            for line, name in _imports(path):
                if name in forbidden:
                    yield f"{path.relative_to(root)}:{line}: {package.module} may not import {name}"


def _imports(path: Path) -> Iterator[tuple[int, str]]:
    """The top-level package of every import, `importlib.import_module("...")` included."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name.partition(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.lineno, node.module.partition(".")[0]
        elif isinstance(node, ast.Call) and node.args:
            called = node.func.attr if isinstance(node.func, ast.Attribute) else None
            argument = node.args[0]
            if called == "import_module" and isinstance(argument, ast.Constant):
                yield node.lineno, str(argument.value).partition(".")[0]


def check_vendors(root: Path) -> Iterator[str]:
    names = _list(root / "tools/checks/vendors.txt")
    words = "|".join(re.escape(n).replace(r"\*", "[a-z0-9]*") for n in names)
    # `_` and digits end a word here, so that `hp_mode` is found and `graph` is not.
    pattern = re.compile(rf"(?<![a-z])(?:{words})(?![a-z])", re.IGNORECASE)
    for folder in VENDOR_FREE:
        for path in sorted((root / folder).rglob("*")):
            inside = path.relative_to(root / folder)
            if path.suffix not in SOURCE_SUFFIXES or _is_test(inside):
                continue
            if path.is_relative_to(root / BUILT):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if found := pattern.search(line):
                    yield f"{path.relative_to(root)}:{number}: names a vendor: {found[0]!r}"


def _is_test(path: Path) -> bool:
    return "tests" in path.parts or "node_modules" in path.parts or ".test." in path.name


#: What the UI is built into: other people's code, minified. Its source, `ui/src`, is checked.
BUILT = Path("packages/zxanner-service/zxanner_service/web")


def check_dependencies(root: Path) -> Iterator[str]:
    for package in packages(root):
        if not package.is_backend:
            continue
        allowlist = package.folder / "allowed-dependencies.txt"
        if not allowlist.is_file():
            yield f"{package.folder.name}: a backend needs an allowed-dependencies.txt"
            continue
        allowed = {_name(n) for n in _list(allowlist)}
        optional = package.project.get("optional-dependencies", {}).values()
        declared = [
            *package.project.get("dependencies", []),
            *(d for group in optional for d in group),
        ]
        for dependency in declared:
            if _name(dependency) not in allowed:
                yield f"{package.folder.name}: {_name(dependency)} is not in its allowlist"


def check_forbidden_packages(root: Path) -> Iterator[str]:
    forbidden = _list(root / "tools/checks/forbidden-packages.txt")
    for lockfile, names in _locked(root):
        for name in sorted(names):
            if any(fnmatch.fnmatchcase(name, pattern) for pattern in forbidden):
                yield f"{lockfile.relative_to(root)}: {name} is forbidden"


def _locked(root: Path) -> Iterator[tuple[Path, set[str]]]:
    python = root / "uv.lock"
    if python.is_file():
        yield python, {p["name"] for p in tomllib.loads(python.read_text())["package"]}
    npm = root / "ui" / "package-lock.json"
    if npm.is_file():
        keys = json.loads(npm.read_text())["packages"]
        yield npm, {key.rpartition("node_modules/")[2] for key in keys if key}


def _name(requirement: str) -> str:
    return (
        re.split(r"[^A-Za-z0-9._-]", requirement.strip(), maxsplit=1)[0].lower().replace("_", "-")
    )


def _list(path: Path) -> list[str]:
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


CHECKS = (check_layering, check_vendors, check_dependencies, check_forbidden_packages)


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("usage: structure.py <repository>", file=sys.stderr)
        return 2
    root = Path(arguments[0]).resolve()
    problems = [problem for check in CHECKS for problem in check(root)]
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"structure: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
