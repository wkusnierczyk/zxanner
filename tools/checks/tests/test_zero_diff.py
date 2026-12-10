import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "zero-diff.sh"


@pytest.mark.parametrize(
    ("changed", "arguments", "clean"),
    [
        (
            ["packages/zxanner-sane/a.py", "fixtures/x/y.txt", "devices/quirks/a.yaml", "uv.lock"],
            [],
            True,
        ),
        (["packages/zxanner-sane/a.py", "packages/zxanner-core/b.py"], [], False),
        (["packages/zxanner-sanely/a.py"], [], False),
        (["packages/zxanner-new/a.py"], ["packages/zxanner-new/"], True),
    ],
)
def test_what_lies_outside(
    tmp_path: Path, changed: list[str], arguments: list[str], clean: bool
) -> None:
    def git(*given: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *identity, *given], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    for name in changed:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("new")
    git("add", "-A")
    git("commit", "-q", "-m", "change")
    result = subprocess.run(
        [str(SCRIPT), "HEAD^", "HEAD", *arguments],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is clean, result.stdout
