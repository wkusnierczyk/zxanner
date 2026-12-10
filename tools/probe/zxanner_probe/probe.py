"""The probe itself."""

from __future__ import annotations

import asyncio
import csv
import io
import ipaddress
import json
import math
import time
from collections.abc import Callable, Iterable
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from PIL import Image, ImageStat
from zxanner_device.backend import (
    DeliveredPage,
    DeviceDescriptor,
    JobHandle,
    ScannerBackend,
    ScanRequest,
)
from zxanner_device.capabilities import Capabilities, DiscreteResolutions, Region
from zxanner_device.delivery import DeliveryWarning
from zxanner_device.errors import ErrorCode, ScannerError
from zxanner_device.quirks import QuirkBook
from zxanner_device.recording import Recorder
from zxanner_device.validate import ValidatedRequest, require

from zxanner_probe.matrix import matches, matrix, name
from zxanner_probe.scrub import Scrubber

COLUMNS = (
    "configuration", "source", "color", "bits", "format", "requested_x", "requested_y",
    "region_width_mm", "region_height_mm", "outcome", "page", "width", "height", "delivered_x",
    "delivered_y", "channels", "delivered_bits", "delivered_format", "bytes", "seconds", "noise",
    "warnings",
)  # fmt: skip

#: Seconds to wait for a device that stays busy after a job.
BUSY_LIMIT = 30.0

#: Faults that need a person, with what to ask and what the device should then say.
BY_HAND = {
    "feeder_empty": ("Take all paper out of the feeder.", ErrorCode.FEEDER_EMPTY),
    "cover_open": ("Put paper in the feeder, then open its cover.", ErrorCode.COVER_OPEN),
}


@dataclass
class Options:
    only: dict[str, str] = field(default_factory=dict)
    limit: int | None = None
    #: Sheets each scan takes from a feeder; 0 for as many as there are. Left out, a configuration takes
    #: one, and a soak run, which is there to see jobs end by themselves, all.
    sheets: int | None = None
    strip: bool = False
    patch: Region | None = None
    keep: Path | None = None
    #: The key under which the device is filed, `<vendor>/<model>`.
    key: str | None = None
    #: Asks a person to do something and waits; `None` when nobody is there.
    ask: Callable[[str], None] | None = None
    say: Callable[[str], None] = print


class Probe:
    def __init__(
        self,
        recorder: Recorder,
        backend: ScannerBackend,
        device: DeviceDescriptor,
        capabilities: Capabilities,
        root: Path,
        options: Options,
    ) -> None:
        self.recorder, self.backend, self.device = recorder, backend, device
        self.capabilities, self.root, self.options = capabilities, root, options
        self.key = options.key or device.key
        self.scrubber = Scrubber([device.serial, device.uuid, *_host(device.address)])
        self.patience = BUSY_LIMIT
        self.fixtures = root / "fixtures" / self.key
        self.rows: list[dict[str, Any]] = []
        self.candidates: list[dict[str, Any]] = []
        self.faults: list[str] = []
        self.known_warnings: set[str] = set()

    @classmethod
    async def open(cls, recorder: Recorder, address: str, root: Path, options: Options) -> Probe:
        # Without quirks: what is already known about a device must not hide what it does.
        backend = recorder.backend(QuirkBook())
        device = await backend.connect(address)
        capabilities = await backend.capabilities(device.id)
        await backend.status(device.id)
        return cls(recorder, backend, device, capabilities, root, options)

    def plan(self) -> list[ScanRequest]:
        every = matrix(self.capabilities, strip=self.options.strip)
        chosen = [r for r in every if matches(r, self.options.only)]
        return chosen[: self.options.limit]

    async def run(self) -> None:
        self._write_documents()
        try:
            await self._steps()
        finally:
            # Also after Ctrl-C or a fault: what has been measured took paper and time.
            self._write_summary()

    async def _steps(self) -> None:
        say = self.options.say
        plan = self.plan()
        for number, request in enumerate(plan, 1):
            say(f"[{number}/{len(plan)}] {name(request)}")
            await self._configuration(request)
        say("busy after a job")
        await self._after_job()
        say("busy during a job, and cancelling")
        await self._busy_and_cancel()
        if self.options.ask:
            for fault, (instruction, expected) in BY_HAND.items():
                await self._by_hand(fault, instruction, expected)

    # The steps

    async def _configuration(self, request: ScanRequest) -> None:
        validated = require(request, self.capabilities)
        self.recorder.take()
        started = time.perf_counter()
        pages: list[DeliveredPage] = []
        shapes: list[dict[str, Any]] = []
        outcome = "completed"
        while True:
            try:
                job, _ = await self.start(validated)
                started = time.perf_counter()
                async with aclosing(self.backend.pages(job)) as arriving:
                    async for page in arriving:
                        seconds = round(time.perf_counter() - started, 3)
                        started = time.perf_counter()
                        pages.append(page)
                        shapes.append(_shape(page, seconds))
                        self.rows.append(self._row(request, page, seconds))
                        self._keep(request, page)
                        if len(pages) == self.most(validated, usual=1):
                            break  # which cancels the job, and leaves the rest of the stack
            except ScannerError as error:
                if error.code is ErrorCode.FEEDER_EMPTY and self.options.ask:
                    self.options.ask("The feeder is empty. Put paper in it.")
                    self.recorder.take()
                    started = time.perf_counter()
                    continue
                outcome = error.code.value
                self.options.say(f"  {error}")
                self.rows.append(self._failed_row(request, outcome))
            break
        settings = self.recorder.settings(validated)
        record = {"settings": settings, "outcome": outcome, "pages": shapes}
        evidence = self._write_json(f"jobs/{name(request)}.json", record)
        self._judge(request, pages, evidence)

    def most(self, validated: ValidatedRequest, usual: int) -> int | None:
        """The pages to take in one scan: both sides of each sheet where the source reads both."""
        source = validated.source
        sheets = usual if self.options.sheets is None else self.options.sheets
        return sheets * (2 if source.duplex else 1) if source.multi_page and sheets else None

    async def start(self, validated: ValidatedRequest) -> tuple[JobHandle, float]:
        """Starts a job, after the time that a device may need to be done with the one before."""
        began = time.perf_counter()
        while True:
            try:
                job = await self.backend.start(self.device.id, validated)
                return job, time.perf_counter() - began
            except ScannerError as error:
                if error.code is not ErrorCode.BUSY:
                    raise
                if time.perf_counter() - began > self.patience:
                    # It will hardly do better the next time, and there may be many to come.
                    self.patience = min(self.patience, 2.0)
                    raise
                await asyncio.sleep(0.2)

    async def _after_job(self) -> None:
        """Whether the device takes a job right after another, and if not, when it does."""
        validated = self._quick()
        if validated is None:
            return
        self.recorder.take()
        try:
            await self._drain((await self.start(validated))[0])
            started = time.perf_counter()
            busy = False
            while True:
                try:
                    job = await self.backend.start(self.device.id, validated)
                    break
                except ScannerError as error:
                    if error.code is not ErrorCode.BUSY:
                        raise
                    busy = True
                    if time.perf_counter() - started > BUSY_LIMIT:
                        self._candidate(
                            "always_delete_job_after_last_page",
                            "delete-after-complete",
                            self._write_json("faults/busy-after-job.json", {"outcome": "busy"}),
                            "still busy after the limit; check that deleting the job frees it",
                        )
                        return
                    await asyncio.sleep(0.2)
            waited = time.perf_counter() - started
            await self._drain(job)
        except ScannerError as error:
            self.options.say(f"  {error}")
            return
        if busy:
            record = {"outcome": "busy", "free_after_seconds": round(waited, 2)}
            tries = 5
            self._candidate(
                {
                    "retry_busy_after_ms": max(round(waited * 2000 / tries), 100),
                    "max_retries": tries,
                },
                "busy-grace",
                self._write_json("faults/busy-after-job.json", record),
                f"free again after {waited:.1f} s; the quirk allows twice that",
            )

    async def _busy_and_cancel(self) -> None:
        validated = self._quick()
        if validated is None:
            return
        self.recorder.take()
        try:
            job = await self.backend.start(self.device.id, validated)
        except ScannerError as error:
            self.options.say(f"  {error}")
            return
        outcome = "accepted"
        try:
            second = await self.backend.start(self.device.id, validated)
            await self.backend.cancel(second)
        except ScannerError as error:
            outcome = error.code.value
        self._write_json("faults/busy.json", {"outcome": outcome})
        if outcome == ErrorCode.BUSY:
            self.faults.append("busy")
        try:
            await self.backend.cancel(job)
            status = await self.backend.status(self.device.id)
            outcome = f"cancelled, then {status.state.value}"
            self.faults.append("cancel")
        except ScannerError as error:
            outcome = error.code.value
        self._write_json("faults/cancel.json", {"outcome": outcome})

    async def _by_hand(self, fault: str, instruction: str, expected: ErrorCode) -> None:
        feeder = next((s for s in self.capabilities.sources if s.multi_page), None)
        request = next(
            (r for r in matrix(self.capabilities) if feeder and r.source == feeder.name), None
        )
        if request is None or self.options.ask is None:
            return
        self.options.ask(instruction)
        self.recorder.take()
        outcome = "completed"
        try:
            validated = require(request, self.capabilities)
            await self._drain(await self.backend.start(self.device.id, validated))
        except ScannerError as error:
            outcome = error.code.value
        self._write_json(f"faults/{fault.replace('_', '-')}.json", {"outcome": outcome})
        if outcome == expected:
            self.faults.append(fault)
        else:
            self.options.say(f"  expected {expected.value}, got {outcome}")

    def _quick(self) -> ValidatedRequest | None:
        """The quickest scan that needs no paper moved: the glass, at the lowest resolution."""
        every = matrix(self.capabilities, strip=True)
        requests = [r for r in every if self.capabilities.source(r.source).multi_page is False]  # type: ignore[union-attr]
        if not requests:
            self.options.say("  skipped: the device has no flatbed")
            return None
        return require(min(requests, key=lambda r: r.resolution.x), self.capabilities)

    async def _drain(self, job: JobHandle) -> None:
        async with aclosing(self.backend.pages(job)) as pages:
            async for _ in pages:
                pass

    # What is made of it

    def _judge(self, request: ScanRequest, pages: Iterable[DeliveredPage], evidence: str) -> None:
        for page in pages:
            for warning in page.warnings:
                self.options.say(f"  {warning.code}: {warning.detail}")
                if warning.code == DeliveryWarning.RESOLUTION_MISMATCH:
                    dpi = sorted({request.resolution.x, request.resolution.y})
                    self._candidate(
                        {"drop_resolutions": dpi, "source": request.source},
                        f"no-{request.source.replace('_', '-')}-{request.resolution}",
                        evidence,
                        warning.detail,
                    )
                else:
                    self.known_warnings.add(warning.code)

    def _candidate(self, effect: object, id: str, evidence: str, note: str) -> None:
        if all(candidate["id"] != id for candidate in self.candidates):
            entry = {
                "id": id,
                "effect": effect,
                "evidence": evidence,
                "note": self.scrubber.text(note),
            }
            self.candidates.append(entry)

    def _row(self, request: ScanRequest, page: DeliveredPage, seconds: float) -> dict[str, Any]:
        region = request.regions[0]
        across = page.width and round(page.width / region.width * 25.4)
        source = self.capabilities.source(request.source)
        # A feeder stops at the end of the sheet, so the height says nothing about the resolution.
        fixed = source is not None and not source.multi_page
        down = page.height and fixed and round(page.height / region.height * 25.4)
        return self._failed_row(request, "completed") | {
            "page": page.number,
            "width": page.width,
            "height": page.height,
            "delivered_x": across,
            "delivered_y": down or None,
            "channels": page.channels,
            "delivered_bits": page.bits,
            "delivered_format": page.mime,
            "bytes": len(page.data),
            "seconds": seconds,
            "noise": self._noise(request, page),
            "warnings": " ".join(w.code for w in page.warnings),
        }

    def _failed_row(self, request: ScanRequest, outcome: str) -> dict[str, Any]:
        region = request.regions[0]
        return dict.fromkeys(COLUMNS) | {
            "configuration": name(request),
            "source": request.source,
            "color": request.color.value,
            "bits": request.bits,
            "format": request.format,
            "requested_x": request.resolution.x,
            "requested_y": request.resolution.y,
            "region_width_mm": round(region.width, 2),
            "region_height_mm": round(region.height, 2),
            "outcome": outcome,
        }

    def _noise(self, request: ScanRequest, page: DeliveredPage) -> float | None:
        """The standard deviation over the uniform patch, averaged over the channels, in levels."""
        patch = self.options.patch
        if patch is None or page.width is None or not page.mime.startswith("image/"):
            return None
        scale = page.width / request.regions[0].width
        box = (patch.x, patch.y, patch.x + patch.width, patch.y + patch.height)
        Image.MAX_IMAGE_PIXELS = None  # a page at 1200 dpi is over Pillow's limit, and expected
        try:
            with Image.open(io.BytesIO(page.data)) as image:
                part = image.crop(tuple(round(side * scale) for side in box))  # type: ignore[arg-type]
                if part.mode.startswith("I"):  # 16 bits, which Pillow's statistics do not know
                    deviations = [_deviation(list(part.convert("I").getdata())) / 257]
                else:
                    deviations = ImageStat.Stat(part).stddev
        except (OSError, ValueError) as error:
            self.options.say(f"  no noise measured: {error}")
            return None
        return round(sum(deviations) / len(deviations), 3)

    # Files

    def _keep(self, request: ScanRequest, page: DeliveredPage) -> None:
        if self.options.keep:
            self.options.keep.mkdir(parents=True, exist_ok=True)
            suffix = page.mime.rpartition("/")[2]
            path = self.options.keep / f"{name(request)}-{page.number}.{suffix}"
            path.write_bytes(page.data)

    def _write_documents(self) -> None:
        self.fixtures.mkdir(parents=True, exist_ok=True)
        for file, data in self.recorder.documents().items():
            text = self.scrubber.text(data.decode(errors="replace"))
            (self.fixtures / file).write_text(text, encoding="utf-8")

    def _write_json(self, file: str, record: dict[str, Any]) -> str:
        """Writes a record with the exchanges behind it; returns its path as quirks refer to it."""
        path = self.fixtures / file
        path.parent.mkdir(parents=True, exist_ok=True)
        full = self.scrubber.value(record | {"exchanges": self.recorder.take()})
        path.write_text(json.dumps(full, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        return path.relative_to(self.root).as_posix()

    def _write_summary(self) -> None:
        meta = {
            "protocol": self.recorder.protocol,
            "provenance": "recorded",
            "faults": sorted(set(self.faults)),
            "warnings": sorted(self.known_warnings),
        }
        _write_yaml(self.fixtures / "meta.yaml", meta)
        _write_yaml(self.root / "devices" / "profiles" / f"{self.key}.yaml", self._profile())
        candidates = self.root / "devices" / "quirks" / f"{self.key}.candidate"
        if self.candidates:
            # Not `.yaml`: a candidate takes effect only once someone has reviewed and renamed it.
            match = {"make": self.device.make, "model": self.device.model}
            if self.device.firmware:
                match["firmware"] = f">={self.device.firmware}"
            _write_yaml(candidates, {"version": 1, "match": match, "quirks": self.candidates})
        write_csv(self.root / "bench" / "results" / self.key / "phase0.csv", COLUMNS, self.rows)

    def _profile(self) -> dict[str, Any]:
        caps = self.capabilities
        done = [row for row in self.rows if row["outcome"] == "completed"]
        return {
            "make": caps.make,
            "model": caps.model,
            "backend": caps.backend,
            "firmware": self.device.firmware or "not stated by the device",
            "probed": date.today().isoformat(),
            "configurations": {
                "completed": len({row["configuration"] for row in done}),
                "failed": sorted(
                    {r["configuration"] for r in self.rows if r["outcome"] != "completed"}
                ),
            },
            "multiple_regions": caps.multiple_regions,
            "sources": {
                source.name: {
                    "maximum_mm": [round(source.maximum.width, 1), round(source.maximum.height, 1)],
                    "lossless": source.lossless_available,
                    "adjustments": [option.name for option in source.adjustments],
                    "profiles": [
                        {
                            "colors": [f"{c.mode.value}{c.bits}" for c in profile.colors],
                            "formats": [f.mime for f in profile.formats],
                            "resolutions": [str(r) for r in profile.resolutions.values]
                            if isinstance(profile.resolutions, DiscreteResolutions)
                            else profile.resolutions.model_dump(mode="json", exclude={"kind"}),
                        }
                        for profile in source.profiles
                    ],
                }
                for source in caps.sources
            },
            "extras": [option.name for option in caps.extras],
        }


def _deviation(values: list[int]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))


def _host(address: str) -> list[str]:
    """The name in a device's address. A number is recognised wherever it stands."""
    host = urlsplit(address).hostname if "://" in address else None
    try:
        ipaddress.ip_address(host or "0.0.0.0")
    except ValueError:
        return [host] if host else []
    return []


SOAK_COLUMNS = ("run", "outcome", "pages", "seconds", "warnings", "detail")


async def soak(probe: Probe, runs: int, source: str) -> list[dict[str, Any]]:
    """The same scan over and over: the Phase 1 gate's count of hung jobs and unknown ends."""
    options = probe.options
    request = next(r for r in probe.plan() if r.source == source)
    validated = require(request, probe.capabilities)
    rows: list[dict[str, Any]] = []
    path = probe.root / "bench" / "results" / probe.key / "reliability.csv"
    while len(rows) < runs:
        started = time.perf_counter()
        pages: list[DeliveredPage] = []
        outcome, detail = "completed", ""
        try:
            job, _ = await probe.start(validated)
            async with aclosing(probe.backend.pages(job)) as arriving:
                async for page in arriving:
                    pages.append(page)
                    if len(pages) == probe.most(validated, usual=0):
                        break
        except ScannerError as error:
            if error.code is ErrorCode.FEEDER_EMPTY and options.ask:
                options.ask("The feeder is empty. Put paper in it.")
                continue
            outcome, detail = error.code.value, probe.scrubber.text(error.detail)
        rows.append(
            {
                "run": len(rows) + 1,
                "outcome": outcome,
                "pages": len(pages),
                "seconds": round(time.perf_counter() - started, 2),
                "warnings": " ".join(sorted({w.code for p in pages for w in p.warnings})),
                "detail": detail,
            }
        )
        options.say(f"[{len(rows)}/{runs}] {outcome}, {len(pages)} page(s) {detail}".rstrip())
        # Each time, so that an interrupted run keeps what it has.
        write_csv(path, SOAK_COLUMNS, rows)
        if outcome == ErrorCode.FEEDER_EMPTY:
            break
    return rows


def write_csv(path: Path, columns: Iterable[str], rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(columns), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _write_yaml(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(text, encoding="utf-8")


def _shape(page: DeliveredPage, seconds: float) -> dict[str, Any]:
    fields = page.model_dump(include={"mime", "width", "height", "channels", "bits"})
    warnings = [w.code for w in page.warnings]
    return fields | {"bytes": len(page.data), "seconds": seconds, "warnings": warnings}
