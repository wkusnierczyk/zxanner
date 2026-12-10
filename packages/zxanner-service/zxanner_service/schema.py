"""Writes the contract: the OpenAPI schema and the JSON Schema of the capability model.

    python -m zxanner_service.schema <directory> [--check]

Both files are committed. `--check` fails when they are not what the code says.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from zxanner_device.capabilities import capabilities_schema

from zxanner_service.main import create_app


def contract() -> dict[str, str]:
    """The contract's files and their text."""
    with tempfile.TemporaryDirectory() as data:
        openapi = create_app(Path(data), look_around=False).openapi()
    # The version goes up with every release, and is no part of the contract.
    openapi["info"]["version"] = "0"
    return {
        "openapi.json": _text(openapi),
        "capabilities.schema.json": _text(capabilities_schema()),
    }


def _text(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def main(arguments: list[str]) -> int:
    folder = Path(arguments[0])
    stale = []
    for name, text in contract().items():
        path = folder / name
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(name)
        if "--check" not in arguments:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path}")
    if stale and "--check" in arguments:
        print(f"{', '.join(stale)}: not what the code says; run `make openapi`", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
