from importlib.metadata import EntryPoint, EntryPoints

import pytest
from zxanner_device import registry
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import QuirkBook


class Dummy:
    name = "dummy"

    def __init__(self, quirks: QuirkBook) -> None:
        self.quirks = quirks


@pytest.fixture(autouse=True)
def installed(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = EntryPoints(
        (
            EntryPoint("dummy", f"{__name__}:Dummy", registry.GROUP),
            EntryPoint("broken", "zxanner_device.no_such_module:Thing", registry.GROUP),
        )
    )

    def fake(**wanted: str) -> EntryPoints:
        return entries.select(**wanted)

    monkeypatch.setattr(registry, "entry_points", fake)
    monkeypatch.setattr(EntryPoint, "load", _load)


def _load(entry: EntryPoint) -> type:
    if entry.name == "dummy":
        return Dummy
    raise ModuleNotFoundError(entry.value)


def test_a_backend_is_found_and_given_the_quirks() -> None:
    book = QuirkBook()
    assert registry.available() == ("broken", "dummy")
    backend = registry.load("dummy", book)
    assert isinstance(backend, Dummy)
    assert backend.quirks is book


def test_a_missing_backend_says_what_there_is() -> None:
    with pytest.raises(ScannerError, match="broken, dummy") as caught:
        registry.load("none", QuirkBook())
    assert caught.value.code is ErrorCode.BACKEND_MISSING


def test_a_backend_that_does_not_load_does_not_stop_the_others() -> None:
    loaded, failed = registry.load_all(QuirkBook())
    assert list(loaded) == ["dummy"]
    assert failed["broken"].code is ErrorCode.BACKEND_MISSING
