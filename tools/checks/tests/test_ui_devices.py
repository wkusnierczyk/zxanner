import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
import ui_devices


async def test_the_uis_test_devices_are_what_the_service_says() -> None:
    committed = ui_devices.TARGET.read_text(encoding="utf-8")
    assert committed == await ui_devices.collect(), "stale: run `python tools/ui_devices.py`"
