from pathlib import Path

import pytest
from zxanner_device.backend import DeviceDescriptor
from zxanner_device.capabilities import (
    Capabilities,
    Color,
    ColorMode,
    DiscreteResolutions,
    Format,
    Resolution,
    SettingProfile,
    Size,
    SourceCapabilities,
)
from zxanner_device.options import NumberOption
from zxanner_device.quirks import Match, QuirkBook, QuirkError, Retry, check, devices_root, main

DEVICE = DeviceDescriptor(backend="escl", make="Acme", model="Acme Scan 1 Pro", firmware="2.10")
HEAD = "version: 1\nmatch: {make: ACME, model: 'scan 1*'}\nquirks:\n"


def repository(root: Path, quirks: str, head: str = HEAD) -> Path:
    folder = root / "devices" / "quirks" / "acme"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scan-1.yaml").write_text(head + quirks)
    (root / "fixtures").mkdir(exist_ok=True)
    (root / "fixtures" / "busy.json").write_text("{}")
    return root


def quirk(effect: str, name: str = "one", evidence: str = "fixtures/busy.json") -> str:
    return f"  - {{id: {name}, effect: {effect}, evidence: {evidence}}}\n"


def capabilities() -> Capabilities:
    sources = tuple(
        SourceCapabilities(
            name=name,
            multi_page=name == "feeder",
            maximum=Size(width=200, height=300),
            minimum=Size(width=1, height=1),
            profiles=(
                SettingProfile(
                    colors=(Color(mode=ColorMode.GREY, bits=8),),
                    formats=(Format(mime="image/jpeg"),),
                    resolutions=DiscreteResolutions(
                        values=tuple(Resolution.square(d) for d in (300, 600))
                    ),
                ),
            ),
            adjustments=(NumberOption(name="sharpen", minimum=0, maximum=4),),
        )
        for name in ("flatbed", "feeder")
    )
    return Capabilities(make="Acme", model="Scan 1 Pro", backend="escl", sources=sources)


@pytest.mark.parametrize(
    ("make", "model", "firmware", "expected"),
    [
        ("acme", "Scan 1 Pro", "", True),
        ("Acme", "Acme Scan 1*", "", True),
        ("Acme", "Scan 2*", "", False),
        ("Other", "*", "", False),
        ("Acme", "*", ">=2.9", True),  # 2.10 is after 2.9
        ("Acme", "*", ">=2.0, <2.10", False),
        ("Acme", "*", "==2.10.0", True),
        ("Acme", "*", "!=2.10", False),
    ],
)
def test_matching(make: str, model: str, firmware: str, expected: bool) -> None:
    assert Match(make=make, model=model, firmware=firmware).matches(DEVICE) is expected


def test_an_unknown_firmware_meets_no_condition() -> None:
    unknown = DEVICE.model_copy(update={"firmware": ""})
    assert not Match(make="Acme", model="*", firmware=">=1").matches(unknown)


def test_effects(tmp_path: Path) -> None:
    quirks = (
        quirk("always_delete_job_after_last_page", "delete")
        + quirk("{retry_busy_after_ms: 1500, max_retries: 5}", "busy")
        + quirk("{retry_wake_after_ms: 200, max_retries: 9}", "wake")
        + quirk("{omit_settings: [sharpen]}", "omit")
        + quirk("{drop_resolutions: [600], source: feeder}", "drop")
    )
    book = QuirkBook.load(repository(tmp_path, quirks) / "devices")
    found = book.for_device(DEVICE)
    assert found.ids == ("delete", "busy", "wake", "omit", "drop")
    assert found.delete_after_last_page
    assert found.busy_retry == Retry(after_ms=1500, max_retries=5)
    assert found.wake_retry == Retry(after_ms=200, max_retries=9)
    flatbed, feeder = found.correct(capabilities()).sources
    assert flatbed.profiles[0].resolutions.accepts(Resolution.square(600))
    assert not feeder.profiles[0].resolutions.accepts(Resolution.square(600))
    assert flatbed.adjustments == ()


def test_a_device_without_quirks(tmp_path: Path) -> None:
    book = QuirkBook.load(repository(tmp_path, quirk("{omit_settings: [sharpen]}")) / "devices")
    found = book.for_device(DEVICE.model_copy(update={"model": "Other"}))
    assert found.ids == ()
    assert found.busy_retry.max_retries == 0
    assert found.correct(capabilities()) == capabilities()


@pytest.mark.parametrize(
    "effect",
    [
        "run_this_code",
        "{retry_busy_after_ms: 1500}",
        "{retry_busy_after_ms: 1, max_retries: 1, x: 1}",
    ],
)
def test_an_effect_outside_the_vocabulary_does_not_load(tmp_path: Path, effect: str) -> None:
    root = repository(tmp_path, quirk(effect))
    with pytest.raises(QuirkError):
        QuirkBook.load(root / "devices")
    assert len(check(root)) == 1


def test_a_quirk_that_leaves_nothing_is_an_error(tmp_path: Path) -> None:
    book = QuirkBook.load(repository(tmp_path, quirk("{drop_resolutions: [300, 600]}")) / "devices")
    with pytest.raises(QuirkError, match="no resolution"):
        book.for_device(DEVICE).correct(capabilities())


def test_a_bad_firmware_condition_and_a_repeated_id(tmp_path: Path) -> None:
    good = quirk("always_delete_job_after_last_page")
    bad_head = HEAD.replace("'scan 1*'", "'scan 1*', firmware: 'about 2'")
    assert "not understood" in check(repository(tmp_path / "a", good, bad_head))[0]
    assert "used twice" in check(repository(tmp_path / "b", good + good))[0]


def test_every_quirk_needs_evidence(tmp_path: Path) -> None:
    good = quirk("always_delete_job_after_last_page")
    assert main(["check", str(repository(tmp_path, good))]) == 0
    missing = quirk("always_delete_job_after_last_page", evidence="fixtures/none.json")
    assert main(["check", str(repository(tmp_path, missing))]) == 1
    outside = quirk("always_delete_job_after_last_page", evidence="../../../../../../etc/hosts")
    assert main(["check", str(repository(tmp_path, outside))]) == 1
    assert main([]) == 2


def test_the_devices_directory_can_be_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (devices_root() / "quirks").is_dir()
    monkeypatch.setenv("ZXANNER_DEVICES", str(tmp_path))
    assert devices_root() == tmp_path
