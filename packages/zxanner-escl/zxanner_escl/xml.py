"""eSCL documents: reading capabilities and status, writing scan settings.

Elements are matched on their local name. Devices mix the `scan:` and `pwg:` namespaces, and some
put an element in the one the specification does not.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field

from lxml import etree

SCAN = "http://schemas.hp.com/imaging/escl/2011/05/03"
PWG = "http://www.pwg.org/schemas/2010/12/sm"


class XmlError(ValueError):
    """Not the eSCL document it should be."""


@dataclass(frozen=True)
class Range:
    minimum: int
    maximum: int
    step: int = 1
    normal: int | None = None


@dataclass(frozen=True)
class Profile:
    color_modes: tuple[str, ...]
    formats: tuple[str, ...]
    discrete: tuple[tuple[int, int], ...] = ()
    x_range: Range | None = None
    y_range: Range | None = None
    ccd_channels: tuple[str, ...] = ()
    binary_renderings: tuple[str, ...] = ()


@dataclass(frozen=True)
class InputCaps:
    min_width: int
    max_width: int
    min_height: int
    max_height: int
    max_regions: int
    profiles: tuple[Profile, ...]
    intents: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScannerCapabilities:
    version: str
    make_and_model: str
    manufacturer: str = ""
    serial: str = ""
    uuid: str = ""
    platen: InputCaps | None = None
    adf_simplex: InputCaps | None = None
    adf_duplex: InputCaps | None = None
    feeder_capacity: int | None = None
    adjustments: Mapping[str, Range] = field(default_factory=dict)
    flags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class JobInfo:
    uri: str
    state: str
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScannerStatus:
    state: str
    adf_state: str = ""
    jobs: tuple[JobInfo, ...] = ()


#: `<Name>Support` elements, the setting they belong to being `<Name>`.
ADJUSTMENTS = (
    "Brightness",
    "CompressionFactor",
    "Contrast",
    "Gamma",
    "Highlight",
    "NoiseRemoval",
    "Shadow",
    "Sharpen",
    "Threshold",
)
#: Elements whose presence with the value `true` declares a switch.
FLAGS = ("BlankPageDetection", "BlankPageDetectionAndRemoval")


def parse_capabilities(data: bytes) -> ScannerCapabilities:
    root = _parse(data, "ScannerCapabilities")
    named = {p.get("name"): p for p in _all(root, "SettingProfile") if p.get("name") and len(p) > 0}
    platen = _child(root, "Platen")
    adf = _child(root, "Adf")
    platen_caps = _child(platen, "PlatenInputCaps")
    simplex = _child(adf, "AdfSimplexInputCaps")
    duplex = _child(adf, "AdfDuplexInputCaps")
    adjustments = {
        name: found
        for name in ADJUSTMENTS
        if (found := _range(_child(root, f"{name}Support"))) is not None
    }
    return ScannerCapabilities(
        version=_text(root, "Version") or "2.0",
        make_and_model=_text(root, "MakeAndModel"),
        manufacturer=_text(root, "Manufacturer"),
        serial=_text(root, "SerialNumber"),
        uuid=_text(root, "UUID"),
        platen=_input_caps(platen_caps, named) if platen_caps is not None else None,
        adf_simplex=_input_caps(simplex, named) if simplex is not None else None,
        adf_duplex=_input_caps(duplex, named) if duplex is not None else None,
        feeder_capacity=_int(adf, "FeederCapacity"),
        adjustments=adjustments,
        flags=frozenset(f for f in FLAGS if _text(root, f).lower() == "true"),
    )


def parse_status(data: bytes) -> ScannerStatus:
    root = _parse(data, "ScannerStatus")
    jobs = tuple(
        JobInfo(
            uri=_text(job, "JobUri"),
            state=_text(job, "JobState"),
            reasons=tuple(_texts(job, "JobStateReason")),
        )
        for job in _all(root, "JobInfo")
    )
    return ScannerStatus(state=_text(root, "State"), adf_state=_text(root, "AdfState"), jobs=jobs)


@dataclass(frozen=True)
class ScanSettings:
    """One job's settings in eSCL's own terms; regions are x, y, width, height in 1/300 inch."""

    version: str
    input_source: str
    duplex: bool
    color_mode: str
    x_resolution: int
    y_resolution: int
    format: str
    regions: Sequence[tuple[int, int, int, int]]
    optional: Mapping[str, str] = field(default_factory=dict)


def build_settings(settings: ScanSettings) -> bytes:
    root = etree.Element(f"{{{SCAN}}}ScanSettings", nsmap={"scan": SCAN, "pwg": PWG})

    def add(
        parent: etree._Element, namespace: str, name: str, text: object = None
    ) -> etree._Element:
        element = etree.SubElement(parent, f"{{{namespace}}}{name}")
        if text is not None:
            element.text = str(text)
        return element

    add(root, PWG, "Version", settings.version)
    optional = dict(settings.optional)
    if "Intent" in optional:
        add(root, SCAN, "Intent", optional.pop("Intent"))
    regions = add(root, PWG, "ScanRegions")
    for x, y, width, height in settings.regions:
        region = add(regions, PWG, "ScanRegion")
        add(region, PWG, "Height", height)
        add(region, PWG, "ContentRegionUnits", "escl:ThreeHundredthsOfInches")
        add(region, PWG, "Width", width)
        add(region, PWG, "XOffset", x)
        add(region, PWG, "YOffset", y)
    add(root, PWG, "InputSource", settings.input_source)
    add(root, SCAN, "ColorMode", settings.color_mode)
    add(root, SCAN, "XResolution", settings.x_resolution)
    add(root, SCAN, "YResolution", settings.y_resolution)
    add(root, PWG, "DocumentFormat", settings.format)
    if _version(settings.version) >= (2, 1):
        add(root, SCAN, "DocumentFormatExt", settings.format)
    if settings.input_source == "Feeder":
        add(root, SCAN, "Duplex", "true" if settings.duplex else "false")
    for name, value in optional.items():
        add(root, SCAN, name, value)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split(".") if part.isdigit())


def _parse(data: bytes, expected: str) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as error:
        raise XmlError(f"no well-formed {expected}: {error}") from error
    if _local(root) != expected:
        raise XmlError(f"expected {expected}, got {_local(root)}")
    return root


def _local(element: etree._Element) -> str:
    # Comments and processing instructions have a function for a tag.
    return element.tag.rpartition("}")[2] if isinstance(element.tag, str) else ""


def _all(parent: etree._Element | None, name: str) -> Iterator[etree._Element]:
    if parent is not None:
        yield from (e for e in parent.iter() if _local(e) == name)


def _child(parent: etree._Element | None, name: str) -> etree._Element | None:
    if parent is None:
        return None
    return next((e for e in parent if _local(e) == name), None)


def _text(parent: etree._Element | None, name: str) -> str:
    child = _child(parent, name)
    return (child.text or "").strip() if child is not None else ""


def _texts(parent: etree._Element, name: str) -> Iterator[str]:
    """The distinct values of every such element below `parent`, in order."""
    return iter(dict.fromkeys(t for e in _all(parent, name) if (t := (e.text or "").strip())))


def _int(parent: etree._Element | None, name: str) -> int | None:
    text = _text(parent, name)
    try:
        return int(text) if text else None
    except ValueError as error:
        raise XmlError(f"{name} is not a number: {text!r}") from error


def _range(element: etree._Element | None) -> Range | None:
    if element is None:
        return None
    minimum, maximum = _int(element, "Min"), _int(element, "Max")
    if minimum is None or maximum is None or minimum > maximum:
        return None
    normal = _int(element, "Normal")
    step = max(_int(element, "Step") or 1, 1)
    return Range(minimum, maximum, step, normal)


def _input_caps(element: etree._Element, named: Mapping[str | None, etree._Element]) -> InputCaps:
    max_width, max_height = _int(element, "MaxWidth"), _int(element, "MaxHeight")
    if not max_width or not max_height:
        raise XmlError(f"{_local(element)} states no maximum size")
    profiles = tuple(
        _profile(named.get(p.get("ref"), p))
        for p in _all(_child(element, "SettingProfiles"), "SettingProfile")
    )
    return InputCaps(
        min_width=_int(element, "MinWidth") or 1,
        max_width=max_width,
        min_height=_int(element, "MinHeight") or 1,
        max_height=max_height,
        max_regions=_int(element, "MaxScanRegions") or 1,
        profiles=profiles,
        intents=tuple(_texts(element, "Intent")) + tuple(_texts(element, "SupportedIntent")),
    )


def _profile(element: etree._Element) -> Profile:
    discrete = tuple(
        (x, y)
        for e in _all(element, "DiscreteResolution")
        if (x := _int(e, "XResolution")) and (y := _int(e, "YResolution"))
    )
    formats = (*_texts(element, "DocumentFormat"), *_texts(element, "DocumentFormatExt"))
    return Profile(
        color_modes=tuple(_texts(element, "ColorMode")),
        formats=tuple(dict.fromkeys(formats)),
        discrete=discrete,
        x_range=_range(next(_all(element, "XResolutionRange"), None)),
        y_range=_range(next(_all(element, "YResolutionRange"), None)),
        ccd_channels=tuple(_texts(element, "CcdChannel")),
        binary_renderings=tuple(_texts(element, "BinaryRendering")),
    )
