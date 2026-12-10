from test_validate import DUPLEX, MINIMAL, MIXED
from zxanner_device.capabilities import ColorMode, Format, Resolution
from zxanner_device.suggest import format_rank, suggest
from zxanner_device.validate import ValidatedRequest, validate


def test_a_suggestion_always_validates() -> None:
    for caps in (MIXED, DUPLEX, MINIMAL):
        for source in caps.sources:
            assert isinstance(validate(suggest(caps, source=source.name), caps), ValidatedRequest)


def test_what_is_given_steers_the_rest() -> None:
    fine = suggest(MIXED, resolution=Resolution.square(1200))
    assert (fine.color, fine.format) == (ColorMode.GREY, "image/png")  # colour stops at 300
    assert suggest(MIXED).color is ColorMode.COLOR
    assert suggest(MIXED, format="image/png").color is ColorMode.GREY


def test_what_does_not_fit_is_kept_for_validation_to_explain() -> None:
    assert suggest(MINIMAL, source="feeder", format="image/png").format == "image/png"
    assert suggest(MINIMAL, source="feeder").source == "feeder"


def test_images_come_before_a_pdf() -> None:
    png, jpeg, pdf = (
        Format(mime="image/png", lossless=True),
        Format(mime="image/jpeg", lossless=False),
        Format(mime="application/pdf"),
    )
    assert sorted([pdf, jpeg, png], key=format_rank) == [png, jpeg, pdf]
