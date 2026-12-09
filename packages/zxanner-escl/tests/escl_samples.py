"""Hand-written eSCL documents, shaped by the specification. They describe no real device."""

HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<scan:{root} xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03"'
    ' xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">'
)


def profile(modes: str, resolutions: str, formats: str = "image/jpeg application/pdf") -> str:
    return (
        "<scan:SettingProfile><scan:ColorModes>"
        + "".join(f"<scan:ColorMode>{m}</scan:ColorMode>" for m in modes.split())
        + "</scan:ColorModes><scan:DocumentFormats>"
        + "".join(f"<pwg:DocumentFormat>{f}</pwg:DocumentFormat>" for f in formats.split())
        + "<scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt></scan:DocumentFormats>"
        + f"<scan:SupportedResolutions>{resolutions}</scan:SupportedResolutions>"
        + "<scan:CcdChannels><scan:CcdChannel>NTSC</scan:CcdChannel></scan:CcdChannels>"
        + "</scan:SettingProfile>"
    )


def discrete(*dpi: int) -> str:
    each = "".join(
        f"<scan:DiscreteResolution><scan:XResolution>{d}</scan:XResolution>"
        f"<scan:YResolution>{d}</scan:YResolution></scan:DiscreteResolution>"
        for d in dpi
    )
    return f"<scan:DiscreteResolutions>{each}</scan:DiscreteResolutions>"


RANGE = "".join(
    f"<scan:{axis}ResolutionRange><scan:Min>75</scan:Min><scan:Max>600</scan:Max>"
    f"<scan:Normal>300</scan:Normal><scan:Step>25</scan:Step></scan:{axis}ResolutionRange>"
    for axis in "XY"
)


def size(width: int = 2550, height: int = 3508, regions: int = 1) -> str:
    return (
        f"<scan:MinWidth>50</scan:MinWidth><scan:MaxWidth>{width}</scan:MaxWidth>"
        f"<scan:MinHeight>50</scan:MinHeight><scan:MaxHeight>{height}</scan:MaxHeight>"
        f"<scan:MaxScanRegions>{regions}</scan:MaxScanRegions>"
    )


CAPABILITIES = (
    HEAD.format(root="ScannerCapabilities")
    + "<pwg:Version>2.63</pwg:Version><pwg:MakeAndModel>Acme Scan 1</pwg:MakeAndModel>"
    + "<pwg:SerialNumber>SN1</pwg:SerialNumber>"
    + "<scan:UUID>1111-2222</scan:UUID>"
    + f"<scan:Platen><scan:PlatenInputCaps>{size()}<scan:SettingProfiles>"
    + profile("Grayscale8 RGB24 Infrared", discrete(75, 300, 600))
    + profile("BlackAndWhite1", discrete(300))
    + "</scan:SettingProfiles><scan:SupportedIntents><scan:Intent>Document</scan:Intent>"
    + "<scan:Intent>Photo</scan:Intent></scan:SupportedIntents>"
    + "</scan:PlatenInputCaps></scan:Platen>"
    + f"<scan:Adf><scan:AdfSimplexInputCaps>{size(2550, 4200)}<scan:SettingProfiles>"
    + profile("Grayscale8 RGB24", RANGE)
    + "</scan:SettingProfiles></scan:AdfSimplexInputCaps>"
    + "<scan:FeederCapacity>50</scan:FeederCapacity></scan:Adf>"
    + "<scan:BrightnessSupport><scan:Min>-1000</scan:Min><scan:Max>1000</scan:Max>"
    + "<scan:Normal>0</scan:Normal><scan:Step>1</scan:Step></scan:BrightnessSupport>"
    + "<scan:BlankPageDetection>true</scan:BlankPageDetection>"
    + "</scan:ScannerCapabilities>"
).encode()


def status(
    adf: str = "ScannerAdfLoaded", state: str = "Idle", job: str = "", job_state: str = ""
) -> bytes:
    jobs = ""
    if job:
        jobs = (
            f"<scan:Jobs><scan:JobInfo><pwg:JobUri>{job}</pwg:JobUri>"
            f"<pwg:JobState>{job_state}</pwg:JobState><pwg:JobStateReasons>"
            "<pwg:JobStateReason>SomeReason</pwg:JobStateReason></pwg:JobStateReasons>"
            "</scan:JobInfo></scan:Jobs>"
        )
    return (
        HEAD.format(root="ScannerStatus")
        + f"<pwg:Version>2.63</pwg:Version><pwg:State>{state}</pwg:State>"
        + f"<scan:AdfState>{adf}</scan:AdfState>{jobs}</scan:ScannerStatus>"
    ).encode()
