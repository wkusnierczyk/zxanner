"""The fake eSCL device."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, fields
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Self
from urllib.parse import urlsplit

from lxml import etree
from PIL import Image

from fake_scanner.fixtures import Fixture, Recording
from fake_scanner.paper import Sheet, SheetMaker, encode, numbered, photo_sheet, scan, text_sheet

SCAN = "http://schemas.hp.com/imaging/escl/2011/05/03"
PWG = "http://www.pwg.org/schemas/2010/12/sm"
MODES = {
    "BlackAndWhite1": "bw",
    "Grayscale8": "grey",
    "Grayscale16": "grey",
    "RGB24": "color",
    "RGB48": "color",
}


@dataclass
class Faults:
    """What goes wrong. Everything can be changed while the scanner runs."""

    #: Answer this many job requests with "busy".
    busy: int = 0
    #: Jam once this many pages of a feeder job have been delivered.
    jam_after: int | None = None
    cover_open: bool = False
    #: Give up the job once this many pages have been delivered.
    abort_after: int | None = None
    #: Seconds before each page.
    page_delay: float = 0
    #: Deliver at this many dpi, whatever was asked for.
    deliver_dpi: int | None = None
    #: Deliver this colour mode (`bw`, `grey`, `color`), whatever was asked for.
    deliver_mode: str | None = None
    #: Refuse to delete jobs.
    no_delete: bool = False
    #: Stay busy after a job until it is deleted.
    keep_job: bool = False


@dataclass
class Job:
    id: str
    settings: dict[str, Any]
    total: int | None
    recording: Recording | None = None
    delivered: int = 0
    state: str = "Processing"
    reason: str = ""


@dataclass
class _State:
    sheets: list[Sheet]
    platen: Sheet
    jammed: bool = False
    #: The front of the top sheet has been read and its back is next.
    back_next: bool = False
    jobs: dict[str, Job] = field(default_factory=dict)
    deleted: list[str] = field(default_factory=list)


class _Refused(Exception):
    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class FakeScanner:
    """Use it as a context manager; `address` is what a backend connects to."""

    def __init__(
        self,
        fixture: Fixture,
        *,
        sheets: int | Sequence[Sheet] = 3,
        platen: Sheet | None = None,
        faults: Faults | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        auto_reload: bool = False,
        maker: SheetMaker = numbered,
    ) -> None:
        if fixture.protocol != "escl":
            raise ValueError(f"{fixture.name} speaks {fixture.protocol}, not escl")
        self.fixture = fixture
        self.faults = faults or Faults()
        self.auto_reload = auto_reload
        self._maker = maker
        self._initial: int | Sequence[Sheet] = sheets
        self._capabilities = fixture.read("capabilities.xml")
        self._declared = _Declared(self._capabilities)
        self._state = _State(self._stack(sheets), platen or maker(1))
        self._lock = threading.RLock()
        self._host, self._port = host, port
        self._server: ThreadingHTTPServer | None = None
        self._wake: threading.Timer | None = None

    # Life cycle

    def start(self) -> Self:
        handler = type("Handler", (_Handler,), {"device": self})
        server = _Server((self._host, self._port), handler)
        self._port = server.server_address[1]
        self._server = server
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        return self

    def stop(self) -> None:
        if self._wake:
            self._wake.cancel()
            self._wake = None
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    def sleep(self, seconds: float) -> None:
        """Refuses connections for a while, as a device does that has gone to sleep."""
        self.stop()
        self._wake = threading.Timer(seconds, self.start)
        self._wake.daemon = True
        self._wake.start()

    @property
    def address(self) -> str:
        return f"{self._host}:{self._port}"

    @property
    def port(self) -> int:
        return self._port

    # What a person does at the device

    def load(self, sheets: int | Sequence[Sheet]) -> None:
        """Puts sheets into the feeder in place of any there, and clears a jam."""
        with self._lock:
            self._state.sheets = self._stack(sheets)
            self._state.jammed = False
            self._state.back_next = False

    def clear_jam(self) -> None:
        """Leaves the sheets not yet read in the feeder."""
        with self._lock:
            self._state.jammed = False
            self.faults.jam_after = None

    def place(self, sheet: Sheet) -> None:
        with self._lock:
            self._state.platen = sheet

    # What a test looks at

    @property
    def jobs(self) -> list[Job]:
        with self._lock:
            return list(self._state.jobs.values())

    @property
    def deleted(self) -> list[str]:
        """The ids of the jobs deleted on the device, in order."""
        with self._lock:
            return list(self._state.deleted)

    @property
    def sheets_left(self) -> int:
        with self._lock:
            return len(self._state.sheets)

    def describe(self) -> dict[str, Any]:
        with self._lock:
            return {
                "fixture": self.fixture.name,
                "faults": asdict(self.faults),
                "sheets": len(self._state.sheets),
                "jammed": self._state.jammed,
                "jobs": [asdict(job) | {"recording": None} for job in self._state.jobs.values()],
                "deleted": self._state.deleted,
            }

    def control(self, change: dict[str, Any]) -> None:
        """The same over HTTP, for tests that run elsewhere: `PUT /fake`."""
        with self._lock:
            known = {f.name for f in fields(Faults)}
            for name, value in change.get("faults", {}).items():
                if name not in known:
                    raise _Refused(400, f"no fault {name!r}")
                setattr(self.faults, name, value)
            if change.get("clear_jam"):
                self.clear_jam()
            if "load" in change:
                self.load(int(change["load"]))
            if "picture" in change:
                data = base64.b64decode(change["picture"]["png"])
                with Image.open(io.BytesIO(data)) as picture:
                    self.place(Sheet.from_image(picture, int(change["picture"]["dpi"])))
            if "glass" in change:
                sheets = {"text": text_sheet("On the glass"), "photos": photo_sheet()}
                if change["glass"] not in sheets:
                    raise _Refused(400, f"nothing called {change['glass']!r} to put on the glass")
                self.place(sheets[change["glass"]])
        if "sleep" in change:
            threading.Thread(target=self.sleep, args=(float(change["sleep"]),)).start()

    # The protocol

    def capabilities(self) -> bytes:
        return self._capabilities

    def status(self) -> bytes:
        with self._lock:
            active = any(job.state == "Processing" for job in self._state.jobs.values())
            root = etree.Element(f"{{{SCAN}}}ScannerStatus", nsmap={"scan": SCAN, "pwg": PWG})
            etree.SubElement(root, f"{{{PWG}}}Version").text = self._declared.version
            etree.SubElement(root, f"{{{PWG}}}State").text = "Processing" if active else "Idle"
            if self._declared.has_feeder:
                etree.SubElement(root, f"{{{SCAN}}}AdfState").text = self._adf_state()
            jobs = etree.SubElement(root, f"{{{SCAN}}}Jobs")
            for job in reversed(self._state.jobs.values()):
                info = etree.SubElement(jobs, f"{{{SCAN}}}JobInfo")
                etree.SubElement(info, f"{{{PWG}}}JobUri").text = f"/eSCL/ScanJobs/{job.id}"
                etree.SubElement(info, f"{{{PWG}}}JobUuid").text = job.id
                etree.SubElement(info, f"{{{PWG}}}ImagesCompleted").text = str(job.delivered)
                etree.SubElement(info, f"{{{PWG}}}JobState").text = job.state
                reasons = etree.SubElement(info, f"{{{PWG}}}JobStateReasons")
                if job.reason:
                    etree.SubElement(reasons, f"{{{PWG}}}JobStateReason").text = job.reason
            return etree.tostring(root, xml_declaration=True, encoding="UTF-8")

    def create_job(self, body: bytes) -> Job:
        settings = self._declared.read(body)
        with self._lock:
            if self.faults.busy > 0:
                self.faults.busy -= 1
                raise _Refused(503, "busy")
            held = "Processing", "Held"
            if any(job.state in held for job in self._state.jobs.values()):
                raise _Refused(503, "a job is running")
            total = None
            if settings["source"] == "Platen":
                total = len(settings["regions"])
            elif self._adf_state() != "ScannerAdfLoaded":
                raise _Refused(409, self._adf_state())
            recording = next((r for r in self.fixture.recordings if r.matches(settings)), None)
            job = Job(str(uuid.uuid4()), settings, total, recording)
            self._state.jobs[job.id] = job
            return job

    def next_document(self, job_id: str) -> tuple[bytes, str]:
        with self._lock:
            job = self._job(job_id)
            if job.state != "Processing":
                raise _Refused(404, job.state)
        if self.faults.page_delay:
            time.sleep(self.faults.page_delay)
        with self._lock:
            if job.state != "Processing":
                raise _Refused(404, job.state)
            feeder = job.settings["source"] == "Feeder"
            if self.faults.abort_after is not None and job.delivered >= self.faults.abort_after:
                self._end(job, "Aborted", "AbortedBySystem")
            if feeder and self.faults.cover_open:
                self._end(job, "Aborted", "CoverOpen")
            if (
                feeder
                and self.faults.jam_after is not None
                and job.delivered >= self.faults.jam_after
            ):
                self._state.jammed = True
                self._end(job, "Aborted", "JamInFeeder")
            if (feeder and not self._state.sheets) or job.delivered == job.total:
                if feeder and self.auto_reload:
                    self._state.sheets = self._stack(self._initial)
                held = self.faults.keep_job
                self._end(job, "Held" if held else "Completed", "JobCompletedSuccessfully")
            paper = self._next_side(job) if feeder else self._state.platen
            image = paper if isinstance(paper, Image.Image) else paper.front
            dpi = self._state.platen.dpi if not feeder else self._dpi
            job.delivered += 1
            number = job.delivered
        return self._deliver(job, image, dpi, number)

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            if self.faults.no_delete:
                raise _Refused(405, "deleting is not supported")
            job = self._job(job_id)
            self._state.deleted.append(job_id)
            if job.state == "Processing":
                job.state, job.reason = "Canceled", "JobCanceledByUser"
            elif job.state == "Held":
                job.state = "Completed"

    # Inside

    def _stack(self, sheets: int | Sequence[Sheet]) -> list[Sheet]:
        if isinstance(sheets, int):
            return [self._maker(n) for n in range(1, sheets + 1)]
        return list(sheets)

    def _job(self, job_id: str) -> Job:
        job = self._state.jobs.get(job_id)
        if job is None:
            raise _Refused(404, "no such job")
        return job

    def _end(self, job: Job, state: str, reason: str) -> None:
        """Every end looks the same on the wire; only the status tells them apart."""
        job.state, job.reason = state, reason
        raise _Refused(404, reason)

    def _adf_state(self) -> str:
        if self.faults.cover_open:
            return "ScannerAdfHatchOpen"
        if self._state.jammed:
            return "ScannerAdfJam"
        return "ScannerAdfLoaded" if self._state.sheets else "ScannerAdfEmpty"

    def _next_side(self, job: Job) -> Image.Image:
        sheet = self._state.sheets[0]
        self._dpi = sheet.dpi
        if job.settings["duplex"] and not self._state.back_next:
            self._state.back_next = True
            return sheet.front
        self._state.sheets.pop(0)
        if not self._state.back_next:
            return sheet.front
        self._state.back_next = False
        return sheet.back or Image.new("RGB", sheet.front.size, (252, 252, 250))

    def _deliver(self, job: Job, image: Image.Image, dpi: int, number: int) -> tuple[bytes, str]:
        settings = job.settings
        resolution = settings["resolution"]
        mode = self.faults.deliver_mode or MODES[settings["color"]]
        if self.faults.deliver_dpi:
            resolution = (self.faults.deliver_dpi, self.faults.deliver_dpi)
        regions = settings["regions"]
        feeder = settings["source"] == "Feeder"
        read = scan(
            image, dpi, regions[(number - 1) % len(regions)], resolution, mode, crop_to_sheet=feeder
        )
        mime = settings["format"]
        if job.recording and job.recording.pages:
            # The recorded page's content is not kept, but what is known of its shape is honoured.
            shape = job.recording.pages[min(number, len(job.recording.pages)) - 1]
            mime = shape.get("mime", mime)
            if shape.get("width") and shape.get("height"):
                read = read.resize((shape["width"], shape["height"]))
            if shape.get("channels"):
                bits = shape.get("bits") or 8
                read = read.convert("1" if bits == 1 else "RGB" if shape["channels"] == 3 else "L")
        return encode(read, mime, resolution), mime


class _Declared:
    """What the fixture's capabilities allow. A job outside them is refused, so that a backend that
    sends something the device never declared is caught."""

    def __init__(self, capabilities: bytes) -> None:
        root = etree.fromstring(capabilities)
        self.version = _first(root, "Version") or "2.0"
        self.inputs = {
            "Platen": _find(root, "PlatenInputCaps"),
            "Feeder": _find(root, "AdfSimplexInputCaps"),
            "Duplex": _find(root, "AdfDuplexInputCaps"),
        }
        self.has_feeder = self.inputs["Feeder"] is not None or self.inputs["Duplex"] is not None
        names = {etree.QName(e).localname for e in root if isinstance(e.tag, str)}
        self.optional = {n.removesuffix("Support") for n in names if n.endswith("Support")}
        self.optional |= {n for n in names if n.startswith("BlankPage")}
        self.optional |= {"Intent", "CcdChannel", "BinaryRendering"}

    def read(self, body: bytes) -> dict[str, Any]:
        try:
            root = etree.fromstring(body)
        except etree.XMLSyntaxError as error:
            raise _Refused(400, str(error)) from error
        source = _first(root, "InputSource")
        duplex = _first(root, "Duplex") == "true"
        caps = self.inputs.get("Duplex" if duplex else source)
        if caps is None:
            raise _Refused(409, f"no input {source}, duplex {duplex}")
        color, mime = _first(root, "ColorMode"), _first(root, "DocumentFormat")
        x, y = int(_first(root, "XResolution")), int(_first(root, "YResolution"))
        if not any(self._fits(p, color, mime, x, y) for p in _every(caps, "SettingProfile")):
            raise _Refused(409, f"{color} {mime} at {x}x{y} is not declared")
        regions = [
            tuple(int(_first(r, n)) for n in ("XOffset", "YOffset", "Width", "Height"))
            for r in _every(root, "ScanRegion")
        ]
        limits = {
            n: int(_first(caps, n) or 0) for n in ("MinWidth", "MaxWidth", "MinHeight", "MaxHeight")
        }
        for left, top, width, height in regions:
            if left + width > limits["MaxWidth"] or top + height > limits["MaxHeight"]:
                raise _Refused(409, "a region reaches outside the input")
            if width < limits["MinWidth"] or height < limits["MinHeight"]:
                raise _Refused(409, "a region is too small")
        if len(regions) > int(_first(caps, "MaxScanRegions") or 1):
            raise _Refused(409, "too many regions")
        plain = {
            "Version", "ScanRegions", "InputSource", "Duplex", "ColorMode", "XResolution",
            "YResolution", "DocumentFormat", "DocumentFormatExt",
        }  # fmt: skip
        sent = {etree.QName(e).localname: e.text for e in root if isinstance(e.tag, str)}
        if unknown := sent.keys() - plain - self.optional:
            raise _Refused(409, f"settings the device does not declare: {sorted(unknown)}")
        return {
            "source": source,
            "duplex": duplex,
            "color": color,
            "format": mime,
            "resolution": (x, y),
            "regions": regions,
            "optional": {k: v for k, v in sent.items() if k not in plain},
        }

    @staticmethod
    def _fits(profile: etree._Element, color: str, mime: str, x: int, y: int) -> bool:
        formats = {
            e.text for n in ("DocumentFormat", "DocumentFormatExt") for e in _every(profile, n)
        }
        if color not in {e.text for e in _every(profile, "ColorMode")} or mime not in formats:
            return False
        for pair in _every(profile, "DiscreteResolution"):
            if (int(_first(pair, "XResolution")), int(_first(pair, "YResolution"))) == (x, y):
                return True
        ranges = [_find(profile, f"{axis}ResolutionRange") for axis in "XY"]
        for found, value in zip(ranges, (x, y), strict=True):
            if found is None:
                return False
            low, high = int(_first(found, "Min")), int(_first(found, "Max"))
            if not low <= value <= high or (value - low) % int(_first(found, "Step") or 1):
                return False
        return True


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that goes away mid-request is part of the job; anything else is a bug here."""
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    device: FakeScanner
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        path = urlsplit(self.path).path.rstrip("/")
        if path == "/fake":
            self._send(200, json.dumps(self.device.describe()).encode(), "application/json")
        elif path == "/eSCL/ScannerCapabilities":
            self._send(200, self.device.capabilities(), "text/xml")
        elif path == "/eSCL/ScannerStatus":
            self._send(200, self.device.status(), "text/xml")
        elif path.startswith("/eSCL/ScanJobs/") and path.endswith("/NextDocument"):
            self._try(lambda: self._send(200, *self.device.next_document(path.split("/")[3])))
        else:
            self._send(404)

    def do_POST(self) -> None:
        body = self._body()
        if urlsplit(self.path).path.rstrip("/") != "/eSCL/ScanJobs":
            self._send(404)
            return

        def create() -> None:
            job = self.device.create_job(body)
            # A name that does not resolve, as real devices send.
            self._send(201, headers={"Location": f"http://fake.invalid/eSCL/ScanJobs/{job.id}"})

        self._try(create)

    def do_DELETE(self) -> None:
        def delete() -> None:
            self.device.delete_job(urlsplit(self.path).path.rstrip("/").split("/")[-1])
            self._send(200)

        self._try(delete)

    def do_PUT(self) -> None:
        body = self._body()
        if urlsplit(self.path).path != "/fake":
            self._send(404)
            return

        def change() -> None:
            self.device.control(json.loads(body))
            self._send(200)

        self._try(change)

    def _try(self, action: Any) -> None:
        try:
            action()
        except _Refused as refused:
            self._send(refused.status, refused.message.encode(), "text/plain")

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _send(
        self,
        status: int,
        body: bytes = b"",
        mime: str = "text/plain",
        headers: dict[str, str] | None = None,
    ) -> None:
        # The client may be gone by now: a cancelled scan closes its connection.
        with contextlib.suppress(ConnectionError):
            self.send_response(status)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def _every(parent: etree._Element, name: str) -> list[etree._Element]:
    return [e for e in parent.iter() if isinstance(e.tag, str) and etree.QName(e).localname == name]


def _find(parent: etree._Element, name: str) -> etree._Element | None:
    return next(iter(_every(parent, name)), None)


def _first(parent: etree._Element, name: str) -> str:
    found = _find(parent, name)
    return (found.text or "").strip() if found is not None else ""
