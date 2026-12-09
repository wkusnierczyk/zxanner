"""Each check finds a planted violation, and the repository itself has none."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import structure  # noqa: E402

REPOSITORY = HERE.parent.parent


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for name in ("vendors.txt", "forbidden-packages.txt"):
        write(tmp_path, f"tools/checks/{name}", (HERE / name).read_text())
    for name in ("device", "core", "service", "cli"):
        package(tmp_path, name)
    package(
        tmp_path,
        "new",
        'dependencies = ["pydantic>=2"]\n[project.entry-points."zxanner.backends"]\nnew = "x:Y"\n',
    )
    write(tmp_path, "packages/zxanner-new/allowed-dependencies.txt", "# comment\npydantic\n")
    write(tmp_path, "uv.lock", '[[package]]\nname = "pydantic"\n')
    write(
        tmp_path,
        "ui/package-lock.json",
        json.dumps({"packages": {"": {}, "node_modules/react": {}}}),
    )
    return tmp_path


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def package(root: Path, name: str, more: str = "") -> None:
    write(
        root,
        f"packages/zxanner-{name}/pyproject.toml",
        f'[project]\nname = "zxanner-{name}"\n{more}',
    )
    write(root, f"packages/zxanner-{name}/zxanner_{name}/__init__.py", "import json\n")


def problems(root: Path) -> list[str]:
    return [p for check in structure.CHECKS for p in check(root)]


def test_a_clean_tree_has_no_problems(tree: Path) -> None:
    assert problems(tree) == []
    assert structure.main([str(tree)]) == 0


def test_the_repository_has_no_problems() -> None:
    assert problems(REPOSITORY) == []


@pytest.mark.parametrize(
    ("where", "code"),
    [
        ("core", "from zxanner_new.client import Thing"),
        ("service", "import zxanner_new"),
        ("cli", "def f():\n    import zxanner_new.x as y"),
        ("cli", "import importlib\nimportlib.import_module('zxanner_new')"),
        ("device", "import zxanner_core"),
        ("core", "import fastapi"),
        ("new", "import zxanner_core"),
        ("new", "import numpy as np"),
        ("new", "from cv2 import imread"),
    ],
)
def test_layering(tree: Path, where: str, code: str) -> None:
    write(tree, f"packages/zxanner-{where}/zxanner_{where}/bad.py", code)
    (problem,) = problems(tree)
    assert "may not import" in problem
    assert structure.main([str(tree)]) == 1


def test_a_package_in_no_layer(tree: Path) -> None:
    package(tree, "extra")
    assert "in no layer" in problems(tree)[0]


@pytest.mark.parametrize(
    ("path", "text", "found"),
    [
        ("packages/zxanner-core/zxanner_core/a.py", "if make == 'HP': pass", True),
        ("packages/zxanner-cli/zxanner_cli/a.py", "hp_mode = 1", True),
        ("ui/src/App.tsx", "const x = 'M283fdw'", True),
        ("packages/zxanner-core/zxanner_core/a.py", "graph = 'php sharpen okito'", False),
        ("packages/zxanner-core/tests/test_a.py", "'Canon'", False),
        ("packages/zxanner-new/zxanner_new/a.py", "'Canon'", False),
    ],
)
def test_vendor_names(tree: Path, path: str, text: str, found: bool) -> None:
    write(tree, path, text)
    assert bool(problems(tree)) is found


def test_dependencies_outside_the_allowlist(tree: Path) -> None:
    file = tree / "packages/zxanner-new/pyproject.toml"
    file.write_text(
        file.read_text().replace('"pydantic>=2"', '"pydantic>=2", "Requests[socks]>=1"')
    )
    assert problems(tree) == ["zxanner-new: requests is not in its allowlist"]
    (tree / "packages/zxanner-new/allowed-dependencies.txt").unlink()
    assert "needs an allowed-dependencies.txt" in problems(tree)[0]


def _lock(name: str) -> Callable[[Path], None]:
    return lambda root: write(root, "uv.lock", f'[[package]]\nname = "{name}"\n')


def _npm(name: str) -> Callable[[Path], None]:
    nested = {"packages": {"": {}, f"node_modules/a/node_modules/{name}": {}}}
    return lambda root: write(root, "ui/package-lock.json", json.dumps(nested))


@pytest.mark.parametrize(
    "plant", [_lock("sentry-sdk"), _lock("openai"), _npm("@sentry/react"), _npm("posthog-js")]
)
def test_forbidden_packages(tree: Path, plant: Callable[[Path], None]) -> None:
    plant(tree)
    (problem,) = problems(tree)
    assert "is forbidden" in problem
