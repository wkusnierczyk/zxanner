"""Writes what the service says about the synthetic devices, for the UI's tests to draw controls from.

python tools/ui_devices.py [--check]
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from fake_scanner import FakeScanner, load_fixture
from zxanner_core.workflows import workflows
from zxanner_device.manager import DeviceManager
from zxanner_device.suggest import suggest

TARGET = Path(__file__).resolve().parent.parent / "ui/src/test/devices.json"
NAMES = ("flatbed-adf", "duplex-adf", "flatbed-jpeg-only")


async def collect() -> str:
    found: dict[str, Any] = {}
    async with DeviceManager.installed() as manager:
        for name in NAMES:
            with FakeScanner(load_fixture(f"synthetic/{name}")) as scanner:
                device = await manager.connect(scanner.address)
                capabilities = await manager.capabilities(device.id)
            plain = device.model_copy(update={"address": "http://scanner.test/eSCL"})
            found[name] = {
                "device": plain.model_dump(mode="json"),
                "capabilities": capabilities.model_dump(mode="json"),
                "workflows": [w.model_dump(mode="json") for w in workflows(capabilities)],
                "requests": {
                    s.name: suggest(capabilities, source=s.name).model_dump(mode="json")
                    for s in capabilities.sources
                },
            }
    return json.dumps(found, indent=1, ensure_ascii=False) + "\n"


def main(arguments: list[str]) -> int:
    text = asyncio.run(collect())
    if "--check" in arguments:
        return 0 if TARGET.read_text(encoding="utf-8") == text else 1
    TARGET.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
