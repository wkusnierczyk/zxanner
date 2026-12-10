import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "contract-freeze.sh"


@pytest.mark.parametrize(
    ("changed", "allowed"),
    [
        (["docs/openapi.json"], False),
        (["docs/capabilities.schema.json", "README.md"], False),
        (["docs/openapi.json", "docs/DECISIONS.md"], True),
        (["README.md"], True),
    ],
)
def test_a_contract_change_needs_a_decision(
    tmp_path: Path, changed: list[str], allowed: bool
) -> None:
    def git(*arguments: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        subprocess.run(
            ["git", *identity, *arguments], cwd=tmp_path, check=True, capture_output=True
        )

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    for name in changed:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("new")
    git("add", "-A")
    git("commit", "-q", "-m", "change")
    result = subprocess.run(
        [str(SCRIPT), "HEAD^", "HEAD"], cwd=tmp_path, capture_output=True, check=False
    )
    assert (result.returncode == 0) is allowed
