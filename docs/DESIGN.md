# zxanner. A Customisable Scanning Service and UI

Status: Draft v0.2, preliminary  
Date: 2026-12-01  
Owner: Wacek  
Companion docs: DECISIONS.md, CLAUDE.md (not yet written, see Open questions)  
Reference device: HP Color LaserJet Pro MFP M283fdw (first tested device, not a design target)

## Table of Contents

- [Summary](#summary)
- [Motivation](#motivation)
- [Device independence](#device-independence)
- [Reference device envelope](#reference-device-envelope)
- [Prior art and positioning](#prior-art-and-positioning)
- [Goals](#goals)
- [Non-goals](#non-goals)
- [Architecture](#architecture)
  - [Components](#components)
  - [Repository layout](#repository-layout)
  - [Backend interface](#backend-interface)
  - [Capability model](#capability-model)
  - [eSCL backend](#escl-backend)
  - [Quirks](#quirks)
  - [Capability validation](#capability-validation)
  - [Job lifecycle](#job-lifecycle)
  - [Image pipeline](#image-pipeline)
  - [Workflows](#workflows)
  - [Presets](#presets)
  - [Storage model](#storage-model)
  - [Service API](#service-api)
  - [UI](#ui)
- [Phases](#phases)
  - [Phase 0. Probe and measure](#phase-0-probe-and-measure)
  - [Phase 1. Device layer and eSCL backend](#phase-1-device-layer-and-escl-backend)
  - [Phase 2. Core pipeline, storage and presets](#phase-2-core-pipeline-storage-and-presets)
  - [Phase 3. Service](#phase-3-service)
  - [Phase 4. UI](#phase-4-ui)
  - [Phase 5. Second backend and second device](#phase-5-second-backend-and-second-device)
  - [Phase 6. Quality extensions](#phase-6-quality-extensions)
- [Structural enforcement](#structural-enforcement)
- [Measurement](#measurement)
- [Risks](#risks)
- [Decisions so far](#decisions-so-far)
- [Open questions](#open-questions)

<sub>**Navigation:** ↑↑ table of contents · ↑ parent section · ← previous at this level · ↓ subsection · next at this level →</sub>

## Summary
<sub>[↑↑ TOC](#table-of-contents) · [Motivation →](#motivation)</sub>


zxanner is a scanning application meant to replace vendor apps such as HP Easy Scan. It has three layers: device backends that talk to scanners, a local HTTP service that runs scan jobs and an image pipeline, and a web UI that only calls the service API.

zxanner is device-independent by design (D-010). Nothing above the backend layer knows which scanner it is talking to. Every limit, option and default comes from the capabilities the device declares at runtime. Device-specific behaviour lives in data files (quirks and profiles), not in code branches. The first backend is eSCL, the driverless network protocol most current network scanners speak. The HP M283fdw is the reference device it is developed and tested against.

The scanner's optical limits are accepted (D-001). zxanner does not try to get better raw images than a sensor delivers. What it improves is everything around the sensor: it exposes every setting the device supports, keeps the least-processed data the device can return, and runs a non-destructive, reproducible processing pipeline with presets, batch workflows and typed error reporting.

## Motivation
<sub>[↑↑ TOC](#table-of-contents) · [← Summary](#summary) · [Device independence →](#device-independence)</sub>


Vendor scanning apps, HP Easy Scan included, are limited and limiting. They hide device settings, apply processing you cannot inspect or undo, offer few workflow options, have no API, and are tied to one vendor's hardware. The goal is an application whose quality comes from its software: customisable, scriptable, inspectable, pleasant to use for repeated tasks such as contracts, receipts, multi-page ADF batches, two-sided documents and photo archiving, and not locked to the scanner currently on the desk.

Driverless protocols make this practical. eSCL (Apple AirScan, Mopria) is HTTP plus XML on the local network and is implemented by most current network MFPs from HP, Canon, Epson, Brother, Kyocera, Ricoh, Xerox and others. The sane-airscan project lists the M283fdw as working in eSCL mode. Older or USB-only scanners can be reached through SANE as a second backend.

## Device independence
<sub>[↑↑ TOC](#table-of-contents) · [← Motivation](#motivation) · [Reference device envelope →](#reference-device-envelope)</sub>


This section states the rules. The mechanisms are described under Architecture.

1. **Capabilities drive everything.** Validation, UI controls, defaults and preset resolution all read the device's declared capabilities, normalised into one backend-neutral model. No resolution list, paper size, colour mode or source is hard-coded anywhere.
2. **Backends behind one interface.** Core, service and UI depend on the `ScannerBackend` interface and never on a concrete backend. eSCL is the first implementation. SANE, WSD and vendor protocols such as HP LEDM are further implementations, loaded as plugins.
3. **Quirks are data, not code.** Device misbehaviour (busy after a job, wrong delivered resolution, a missing `DELETE` cleanup) is described in versioned quirk files matched on make, model and firmware. Every quirk entry links to the recorded fixture that shows the behaviour.
4. **Presets express intent.** A preset says "document, greyscale, about 300 dpi, lossless if available". It is resolved against the current device's capabilities when it is used. If it cannot be resolved, the result is a typed rejection with the nearest supported options. A preset may optionally pin exact settings for one device.
5. **Device-specific state is keyed by device.** ICC profiles, calibration data, quirks and measurement results are stored per device (and per source where it matters), never globally.
6. **Independence is tested.** A conformance suite, run against recorded fixtures, defines what a backend and a device must do. A device is supported when it passes. Adding a second device must need no code changes outside backend plugins and quirk or profile data (Phase 5 gate).

## Reference device envelope
<sub>[↑↑ TOC](#table-of-contents) · [← Device independence](#device-independence) · [Prior art and positioning →](#prior-art-and-positioning)</sub>


The HP M283fdw's published specifications, kept as a worked example of what a device envelope looks like and what it implies. zxanner does not encode any of these values. It reads them from the device at runtime.

| Property | Value | Consequence |
|---|---|---|
| Sensor | Contact Image Sensor (CIS) | Shallow depth of field. Book gutters and 3D objects will be soft. |
| Flatbed optical resolution | up to 1200 dpi | Archival and photo work on the flatbed only. |
| ADF optical resolution | up to 300 dpi, colour and mono | ADF is for documents, not photos. |
| Duplex ADF scanning | no | Two-sided originals need the manual-duplex workflow. |
| Colour depth | 24-bit colour, 8-bit grey | No 16-bit-per-channel output, no infrared dust removal. |
| Flatbed max size | 215.9 x 297 mm | A4 or Letter. |
| ADF size range | 102 x 152 mm to 215.9 x 355.6 mm | Small receipts must go on the flatbed. |
| ADF capacity | 50 sheets | Batch size limit. |

These consequences show why workflows are chosen by capability rather than by device. Manual duplex is offered when the selected feeder declares no duplex. On a device with a duplex ADF, the native duplex path is used instead.

Which formats, colour modes, resolutions and adjustments the M283fdw's eSCL actually offers is unknown until the Phase 0 probe. The spec sheet lists JPG, RAW (BMP), PNG, TIFF and PDF, but that describes HP's software, not necessarily what eSCL returns.

## Prior art and positioning
<sub>[↑↑ TOC](#table-of-contents) · [← Reference device envelope](#reference-device-envelope) · [Goals →](#goals)</sub>


This is a build-your-own-tool decision, and the alternatives are good.

- **NAPS2** is an open-source desktop scanning app (Windows, macOS, Linux) and a .NET SDK. It supports WIA, TWAIN, SANE and eSCL, with profiles, deskew, OCR and PDF export. For desktop use it covers much of what zxanner wants, and it is the closest model for a multi-backend design.
- **scanservjs** is a Node web UI over SANE. It runs `scanimage` and offers source selection, resolution, cropping, OCR via Tesseract and an OpenAPI description. It does little image processing and is limited to what `scanimage` exposes.
- **sane-airscan** is a C SANE backend for eSCL and WSD, the reference for driverless scanning on Linux.
- **VueScan** is a commercial app with deep control across many scanners, most valuable for film and high-end devices.
- **Paperless-ngx** is document management downstream of scanning. It is a possible destination, not a competitor.

What zxanner adds relative to these:

- service first: a typed HTTP API that the UI, scripts and other tools all use equally
- a non-destructive pipeline in which immutable masters plus versioned recipes produce outputs reproducibly
- device independence enforced structurally: capability-driven UI, intent-based presets, quirks as data, a conformance suite
- typed outcomes everywhere a silent clamp or drop would hide information
- measured quality claims instead of asserted ones

Why not build on NAPS2: it is .NET and desktop-first, and the goal here is an always-on service with a web UI in the standard Python and TypeScript stack. NAPS2 remains a reference for backend quirks; its changelog records fixes for device-specific eSCL behaviour.

## Goals
<sub>[↑↑ TOC](#table-of-contents) · [← Prior art and positioning](#prior-art-and-positioning) · [Non-goals →](#non-goals)</sub>


1. A backend-neutral device model and a `ScannerBackend` interface covering discovery, capabilities, status, scan jobs, page retrieval and cancellation.
2. An eSCL backend with no native dependencies, developed against the reference device.
3. Validation of every scan request against the device's declared capabilities before it is sent, with typed rejection reasons.
4. A local service with an OpenAPI-described API, a job queue per device and live progress events.
5. A non-destructive image pipeline with geometry, tone, cleanup, OCR and output stages, driven by versioned recipes.
6. Intent-based presets that resolve against whichever device is selected.
7. A web UI that builds its controls from capabilities, covering preview, region selection, scanning, page review and reordering, and export, with no capability the API lacks.
8. Batch workflows chosen by capability: ADF batches, native or manual duplex, multi-photo flatbed splitting.
9. A conformance suite and a generic probe tool, so new devices can be added by recording fixtures and writing data, not code.
10. Measured quality: each quality-oriented stage ships with a metric and a recorded result, per device.

## Non-goals
<sub>[↑↑ TOC](#table-of-contents) · [← Goals](#goals) · [Architecture →](#architecture)</sub>


- Exceeding a device's hardware envelope. No claims of resolution, bit depth or dynamic range a sensor does not have.
- Guaranteed support for every scanner. Devices are supported when they pass the conformance suite; others may work.
- Vendor-specific code in core, service or UI. Vendor behaviour goes into backend plugins or quirk data.
- Reimplementing proprietary drivers or printing.
- Document management (tagging, search, retention). Paperless-ngx exists, and zxanner can deliver to it.
- Multi-user accounts, remote internet access, telemetry, analytics or cloud sync (D-006).
- An LLM at runtime. No model ranks, classifies, names or edits scans (D-008). OCR is classical Tesseract.
- TWAIN and WIA. They are Windows and macOS desktop driver models, and they do not fit an always-on Linux service.

## Architecture
<sub>[↑↑ TOC](#table-of-contents) · [← Non-goals](#non-goals) · [↓ Components](#components) · [Phases →](#phases)</sub>


### Components
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [Repository layout →](#repository-layout)</sub>


```
┌─────────────┐   HTTP/JSON + SSE   ┌──────────────────────────────────┐
│  Web UI     │ ──────────────────▶ │  zxanner service (FastAPI)       │
│ React/Vite  │                     │  device registry · job queues    │
└─────────────┘                     │  events · API                    │
┌─────────────┐                     │              │                   │
│  CLI (zx)   │ ──── same API ────▶ │  zxanner core                    │
└─────────────┘                     │  pipeline · storage · presets    │
                                    │              │                   │
                                    │  zxanner-device                  │
                                    │  ScannerBackend · capability     │
                                    │  model · quirks · conformance    │
                                    └──────────────┬───────────────────┘
                                   plugins         │
                  ┌────────────────┬───────────────┼────────────────┐
                  ▼                ▼               ▼                ▼
            zxanner-escl     zxanner-sane     zxanner-wsd     zxanner-hp-ledm
            (first)          (later)          (if needed)     (if needed)
                  │                │
            eSCL scanners    SANE devices (USB, legacy)
```

Layering is strict (D-003). Backends know nothing about images or storage. `core` knows nothing about HTTP and imports no backend, only the interface. The UI has no privileged path into the service. The CLI can run in-process or against the API.

### Repository layout
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Components](#components) · [Backend interface →](#backend-interface)</sub>


```
zxanner/
  packages/
    zxanner-device/          interface, capability model, quirks engine, conformance suite
      zxanner_device/
        backend.py           ScannerBackend protocol, DeviceId, JobHandle
        capabilities.py      backend-neutral Capabilities model
        validate.py          request vs capabilities, typed rejections
        quirks.py            quirk matching and application
        registry.py          backend plugin discovery (entry points)
        conformance/         tests any backend + device fixture set must pass
    zxanner-escl/            eSCL backend: httpx, zeroconf, pydantic, lxml
      zxanner_escl/
        discovery.py         mDNS _uscan._tcp / _uscans._tcp
        client.py            capabilities, status, jobs, next document, cancel
        mapping.py           eSCL capabilities → neutral model
        xml.py
    zxanner-sane/            SANE backend (Phase 5)
    zxanner-core/            pipeline, storage, presets; numpy, opencv, pillow, ocrmypdf, pikepdf
      zxanner_core/
        storage.py
        recipe.py
        presets.py           intent presets and their resolution
        stages/
        workflows/
    zxanner-service/         FastAPI app, device registry, job queues, SSE
    zxanner-cli/             Typer CLI "zx"
  ui/                        React + Vite + TypeScript
  devices/
    quirks/                  <vendor>/<model>.yaml, versioned, each entry linked to a fixture
    profiles/                <vendor>/<model>.yaml, generated by the probe tool
  fixtures/
    hp/m283fdw/              recorded capabilities, status and job exchanges
  tools/
    probe/                   generic device probe, emits fixtures + profile
    fake-scanner/            fixture-replay server per protocol, with fault injection
  bench/
    results/<vendor>/<model>/
  docs/
    DESIGN.md
    DECISIONS.md
  CLAUDE.md
```

### Backend interface
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Repository layout](#repository-layout) · [Capability model →](#capability-model)</sub>


A sketch of the contract every backend implements.

```python
class ScannerBackend(Protocol):
    name: ClassVar[str]                                    # "escl", "sane", ...

    async def discover(self, timeout: float) -> list[DeviceDescriptor]: ...
    async def capabilities(self, dev: DeviceId) -> Capabilities: ...      # neutral model
    async def status(self, dev: DeviceId) -> DeviceStatus: ...
    async def start(self, dev: DeviceId, req: ValidatedRequest) -> JobHandle: ...
    def pages(self, job: JobHandle) -> AsyncIterator[DeliveredPage]: ...  # one item per page
    async def cancel(self, job: JobHandle) -> None: ...
```

- `DeviceDescriptor` carries make, model, firmware, serial or UUID and backend name. Together these form the stable `DeviceId` that keys quirks, profiles, ICC data and measurements.
- `ValidatedRequest` can only be constructed by `validate.py`, so a backend never receives an unchecked request.
- Backends raise typed errors from a shared set (busy, feeder empty, jam, cover open, timeout, protocol error with detail). Backend-specific detail is attached but never replaces the shared code.

### Capability model
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Backend interface](#backend-interface) · [eSCL backend →](#escl-backend)</sub>


The neutral model is the only thing core, presets and the UI see.

- Per input source (`flatbed`, `feeder`, `feeder_duplex`, and others if a backend declares them): resolutions (discrete set or range), colour modes and bit depths, formats, maximum and minimum region, supported adjustments with their ranges.
- Device-level facts: make, model, firmware, backend, whether multiple regions per job are supported.
- `extras`: backend-specific options, namespaced (`escl.*`, `sane.*`, `hp-ledm.*`). The UI renders them in an Advanced panel generically from their declared type and range. Extras let a capable device show everything it has without the neutral model collapsing to the lowest common denominator.

### eSCL backend
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Capability model](#capability-model) · [Quirks →](#quirks)</sub>


The calls the first backend needs, to be confirmed against the reference device in Phase 0:

| Operation | Request | Notes |
|---|---|---|
| Discover | mDNS `_uscan._tcp`, `_uscans._tcp` | TXT records give the base path (usually `/eSCL`) and UUID. Manual IP as fallback. |
| Capabilities | `GET /eSCL/ScannerCapabilities` | Per input source: resolutions, colour modes, formats, size limits, optional adjustments. |
| Status | `GET /eSCL/ScannerStatus` | Scanner state, ADF state (loaded, empty, jam), active jobs. |
| Create job | `POST /eSCL/ScanJobs` with `ScanSettings` XML | `201` with the job URL in `Location`; `503` when busy. |
| Fetch page | `GET {job}/NextDocument` | One page per call; `404` means no more pages. |
| Cancel | `DELETE {job}` | Also used to clean up after client-side failure. |

`ScanSettings` covers input source, colour mode, X and Y resolution, scan regions in 1/300 inch units, document format, and optional elements such as brightness, contrast, sharpen, threshold, compression factor and blank-page detection. Optional elements are sent only if the capabilities declare them.

### Quirks
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← eSCL backend](#escl-backend) · [Capability validation →](#capability-validation)</sub>


A quirk file matches devices and declares deviations from protocol-standard behaviour.

```yaml
# devices/quirks/hp/m283fdw.yaml  (illustrative; real entries come from Phase 0)
match:
  make: HP
  model: "Color LaserJet MFP M283fdw"
  firmware: ">=20230101"
quirks:
  - id: delete-after-complete
    effect: always_delete_job_after_last_page
    evidence: fixtures/hp/m283fdw/job-flatbed-300-rgb.har
  - id: busy-grace
    effect: { retry_busy_after_ms: 1500, max_retries: 5 }
    evidence: fixtures/hp/m283fdw/busy-after-job.har
```

- Quirk effects come from a closed vocabulary that the quirks engine implements. A quirk file cannot contain code.
- Every entry must reference an evidence fixture. CI fails on a quirk without one.
- Applied quirks are listed in each job's record, so their effect is visible rather than hidden.

### Capability validation
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Quirks](#quirks) · [Job lifecycle →](#job-lifecycle)</sub>


Every scan request is validated against the device's capabilities before submission. Nothing is silently clamped or rounded (D-007).

```python
class Rejection(StrEnum):
    SOURCE_UNAVAILABLE        = "source_unavailable"
    RESOLUTION_UNSUPPORTED    = "resolution_unsupported"
    COLOR_MODE_UNSUPPORTED    = "color_mode_unsupported"
    FORMAT_UNSUPPORTED        = "format_unsupported"
    REGION_OUT_OF_BOUNDS      = "region_out_of_bounds"
    REGION_BELOW_MINIMUM      = "region_below_minimum"
    ADJUSTMENT_UNSUPPORTED    = "adjustment_unsupported"
    PRESET_UNRESOLVABLE       = "preset_unresolvable"
```

A rejection carries the offending field, the requested value and the nearest supported values, so the UI can offer a one-click fix.

After each page arrives, the delivered image is checked against the request: pixel dimensions against resolution and region, channel count against colour mode. A mismatch is a typed warning (`DELIVERED_RESOLUTION_MISMATCH` and similar), never accepted silently. Other eSCL clients have met devices that quietly deliver a different resolution from the one requested. A mismatch confirmed by a fixture becomes a quirk.

### Job lifecycle
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Capability validation](#capability-validation) · [Image pipeline →](#image-pipeline)</sub>


```
requested → validated → submitted → receiving(page n) → completed
     │           │            │              │
     └ rejected  └ rejected   └ busy/error   └ feeder_empty · jam · cancelled · device_error · timeout
```

- The service keeps one queue per device and serialises jobs on it. A second request while one is running returns a typed `busy` with queue position.
- Every terminal state is explicit. If the client disconnects, the service cancels the job on the device and records `cancelled_by_client`.
- Device sleep is handled with a bounded wake-and-retry policy, tuned per device by quirks.

### Image pipeline
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Job lifecycle](#job-lifecycle) · [Workflows →](#workflows)</sub>


The pipeline is non-destructive (D-004) and device-agnostic.

- A **master** is the page exactly as the device delivered it, stored immutably with the request, `DeviceId`, a capabilities snapshot, the applied quirks and timestamps.
- A **recipe** is an ordered, versioned list of typed stages with parameters.
- An **output** is `render(master, recipe)`, cached under a hash of both. Changing a recipe re-renders and never rescans.
- Rendering is deterministic: the same master and recipe produce byte-identical output, and this is tested.
- Stages that need device data (ICC profile, noise model) look it up by the master's `DeviceId`. If none exists, the stage reports `no_device_profile` and passes through. It does not apply another device's data.

Candidate stages:

| Group | Stage | Notes |
|---|---|---|
| Geometry | crop (manual), auto-crop to content, deskew, rotate, auto-orient | Auto-orient via Tesseract orientation detection. |
| Geometry | photo split | Several photos on one flatbed scan, each cropped and deskewed. |
| Tone | levels, curves, white point, gamma | Applied in linear light where it matters. |
| Colour | assign ICC device profile, convert to sRGB or Display P3 | Profile per device and source, built from an IT8 target scan. |
| Document | adaptive binarisation (Sauvola), background whitening, despeckle | For text documents. |
| Print | descreen | Removes halftone moiré from scanned print. |
| Noise | multi-pass averaging | N flatbed scans of the same region, registered and averaged. |
| Pages | blank-page detection | Flags pages for review; never drops them silently. |
| Text | OCR text layer | ocrmypdf and Tesseract, languages pl, de, en. |
| Output | PDF, PDF/A, TIFF, PNG, JPEG | Lossless embedding where the master allows. XMP records preset, recipe hash, `DeviceId` and settings. |

Master quality depends on what each device can return. A device that offers only JPEG yields lossy masters, and the pipeline cannot undo that. The capability model records lossless availability, so the UI can say so instead of implying archival quality.

### Workflows
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Image pipeline](#image-pipeline) · [Presets →](#presets)</sub>


Each workflow declares the capabilities it needs and is offered only when the selected device and source have them.

- **Preview and region.** Needs a flatbed. A fast low-resolution preview, region selection, then a final scan of that region at the target resolution. If the device supports several regions per job they go in one job, otherwise one job each.
- **ADF batch.** Needs a feeder. Pages stream into a document as they arrive. An empty feeder or a jam mid-batch is a typed, resumable state.
- **Duplex.** Uses `feeder_duplex` natively when declared. Otherwise it offers manual duplex: scan fronts, flip, scan backs, interleave automatically, with back pages reversed by default (configurable). Unequal counts produce `DUPLEX_COUNT_MISMATCH` with both counts. Nothing is padded silently.
- **Photo split.** Needs a flatbed. One scan, several photos detected, each saved as its own output.
- **Multi-pass.** Needs a flatbed. N repeated scans of one region, registered and averaged, with the measured noise reduction reported alongside.

### Presets
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Workflows](#workflows) · [Storage model →](#storage-model)</sub>


```yaml
# presets/contract.yaml
version: 3
intent:
  source: [feeder, flatbed]          # preference order
  duplex: auto                       # native if available, else manual workflow
  color: grey
  resolution: { target: 300, tolerance: [200, 400] }
  format: lossless_preferred
recipe: recipes/document-clean@2
output: { format: pdfa, ocr: [pl, de, en], destination: archive }
pins:                                # optional, per device
  hp/m283fdw: { escl.Sharpen: 0 }
```

Resolution walks the intent in order against the selected device's capabilities and records the concrete settings it chose. If no combination satisfies the intent, the result is `PRESET_UNRESOLVABLE` with the closest candidate.

### Storage model
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Presets](#presets) · [Service API →](#service-api)</sub>


Plain files plus SQLite under one data directory.

```
data/
  devices/<device-id>/
    capabilities.json            latest snapshot, plus history
    icc/<source>.icc
    measurements/
  masters/<page-id>.<ext>        immutable
  masters/<page-id>.json         request, device id, capabilities snapshot, quirks, delivery check
  documents/<doc-id>.json
  presets/<name>.yaml
  derived/<hash>.<ext>           cache, safe to delete
  zxanner.sqlite                 index: devices, jobs, pages, documents, events
```

Exports go to configurable destinations. A local folder comes first. A Paperless-ngx consume folder is just another folder.

### Service API
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Storage model](#storage-model) · [UI →](#ui)</sub>


A sketch. The OpenAPI schema is generated from Pydantic models and committed as the contract.

```
GET    /backends                         installed backend plugins
GET    /devices                          discovered and configured devices
POST   /devices/discover
GET    /devices/{id}/capabilities        neutral model, extras included
GET    /devices/{id}/status
GET    /devices/{id}/workflows           workflows available for this device

POST   /scans                            ScanRequest or preset + device → Job, or typed rejection
POST   /presets/{name}/resolve?device=…  dry-run preset resolution
GET    /jobs/{id}
DELETE /jobs/{id}
GET    /jobs/{id}/events                 SSE: page_received, delivery_warning, state_changed

GET    /pages/{id}/master
GET    /pages/{id}/render?recipe=…
POST   /documents
PATCH  /documents/{id}
POST   /documents/{id}/export

GET    /presets
PUT    /presets/{name}
```

Errors use one envelope: `{kind, code, detail, field?, requested?, supported?}`, with `code` drawn from the typed enums.

### UI
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Service API](#service-api)</sub>


React, Vite and TypeScript, served by the service.

- A device picker, and a settings panel built entirely from the selected device's capabilities. Extras appear in a generic Advanced panel.
- A preview canvas with region selection and zoom to real pixels, shown when a flatbed exists.
- A page strip with drag-to-reorder, rotate, delete and per-page recipe override.
- A recipe editor with before and after comparison: live on a downscaled proxy, exact on export.
- Preset management, with a preview of how a preset resolves on the current device.
- A job and event log, showing typed errors with their fix suggestions and the quirks applied.
- Usable from a phone on the LAN (responsive layout, possibly a PWA).

## Phases
<sub>[↑↑ TOC](#table-of-contents) · [← Architecture](#architecture) · [↓ Phase 0. Probe and measure](#phase-0-probe-and-measure) · [Structural enforcement →](#structural-enforcement)</sub>


Each phase ends at a gate with measurable output. Phase N+1 starts only after phase N's gate passes. No UI work before Phase 4.

### Phase 0. Probe and measure
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [Phase 1. Device layer and eSCL backend →](#phase-1-device-layer-and-escl-backend)</sub>


A generic probe tool in `tools/probe/`, run first against the reference device.

- Discover devices over mDNS, dump capabilities and status, commit them to `fixtures/<vendor>/<model>/`.
- Record full HTTP exchanges for a test matrix generated from the device's own capabilities: every source, colour mode, resolution and format it declares.
- Record faults: busy, feeder empty, cancel mid-job, device asleep.
- Emit a draft device profile and candidate quirks for review.
- For the reference device, also probe HP LEDM for formats or controls that eSCL lacks.
- Measure delivered against requested resolution, scan duration, file sizes, and noise on a uniform patch.

**Gate**

- Reference-device fixtures and profile committed. `bench/results/hp/m283fdw/phase0.csv` recorded.
- The probe tool contains no HP-specific logic. The LEDM probe is a separate plugin.
- Open questions 1, 2, 3 and 5 answered and recorded in DECISIONS.md.

### Phase 1. Device layer and eSCL backend
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 0. Probe and measure](#phase-0-probe-and-measure) · [Phase 2. Core pipeline, storage and presets →](#phase-2-core-pipeline-storage-and-presets)</sub>


- `zxanner-device`: interface, neutral capability model, validation, quirks engine, plugin registry, conformance suite.
- `zxanner-escl`: discovery, mapping into the neutral model, job lifecycle, cancel, delivery checks.
- `tools/fake-scanner`: replays fixtures for any recorded device and injects faults.
- CLI: `zx devices`, `zx caps`, `zx status`, `zx scan`.

**Gate**

- The eSCL backend passes the conformance suite on the reference fixtures, every fault scenario included.
- 50 consecutive real ADF scans on the reference device with no hung jobs and no unknown terminal states.
- Differential check: for the same settings, zxanner and `scanimage` with sane-airscan deliver images with the same dimensions and colour mode.

### Phase 2. Core pipeline, storage and presets
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 1. Device layer and eSCL backend](#phase-1-device-layer-and-escl-backend) · [Phase 3. Service →](#phase-3-service)</sub>


- Storage, recipes, intent presets and preset resolution.
- Stages: geometry, tone, document cleanup, blank-page detection, OCR, output.
- Workflows: ADF batch, duplex (native and manual), photo split.
- CLI: `zx process`, `zx export`.

**Gate**

- Determinism: re-rendering every fixture document is byte-identical.
- Preset resolution tested against at least three capability sets: the reference device plus two synthetic ones (a duplex feeder; a flatbed-only scanner limited to JPEG).
- Deskew residual, blank-page precision and recall, and OCR character accuracy recorded on a labelled reference set.

### Phase 3. Service
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 2. Core pipeline, storage and presets](#phase-2-core-pipeline-storage-and-presets) · [Phase 4. UI →](#phase-4-ui)</sub>


- FastAPI app, device registry, per-device queues, SSE events, OpenAPI schema committed.
- CLI can target the API.

**Gate**

- Contract tests against the committed schema.
- A concurrent request on a busy device returns typed `busy` with queue position. Two fake devices scan concurrently without interfering.
- A client disconnect mid-job leads to a device-side cancel and a recorded `cancelled_by_client`.

### Phase 4. UI
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 3. Service](#phase-3-service) · [Phase 5. Second backend and second device →](#phase-5-second-backend-and-second-device)</sub>


**Gate**

- These flows complete end to end without the CLI, on the reference device and on a synthetic duplex device served by the fake scanner: preview, region, scan, review, export; ADF batch with a mid-batch jam; duplex; photo split; preset create, resolve and apply.

### Phase 5. Second backend and second device
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 4. UI](#phase-4-ui) · [Phase 6. Quality extensions →](#phase-6-quality-extensions)</sub>


- `zxanner-sane` backend, mapping SANE options into the neutral model and extras.
- Run the probe tool on a second physical device, preferably a different vendor and ideally reached through a different backend.

**Gate**

- Both backends pass the conformance suite.
- The second device is supported with zero changes outside `packages/zxanner-sane/`, `devices/` and `fixtures/`. The diff is the evidence. If anything else had to change, the abstraction leaked: record why in DECISIONS.md and fix the layer, not the device.

### Phase 6. Quality extensions
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 5. Second backend and second device](#phase-5-second-backend-and-second-device)</sub>


- ICC profiling from an IT8 target, per device and source.
- Multi-pass averaging with registration.
- Descreening.

**Gate**

- Mean ΔE00 on the IT8 patches before and after profiling, recorded per device.
- Noise standard deviation on a uniform patch for N = 1, 2, 4 and 8 passes, recorded against the theoretical 1/√N.
- Descreen evaluated on a fixed set of printed samples, recorded.

## Structural enforcement
<sub>[↑↑ TOC](#table-of-contents) · [← Phases](#phases) · [Measurement →](#measurement)</sub>


These are enforced by CI, not by discipline.

- **Layering.** Import-linter contracts: `core`, `service` and `cli` may import `zxanner-device` but no backend package. Backends may not import `core`, numpy or opencv.
- **No vendor logic above the backend layer.** CI greps `core`, `service`, `cli` and `ui` for vendor and model identifiers (a maintained list: HP, Canon, Epson, Brother, Kyocera, M283 and others) and fails on a match outside tests. Device-specific behaviour must live in a backend plugin or under `devices/`.
- **Quirks need evidence.** CI fails on a quirk entry whose `evidence` path does not exist.
- **Conformance.** Every backend runs the conformance suite against every committed fixture set it supports.
- **Dependency firewall.** CI fails if a backend gains a dependency outside its allowlist.
- **No telemetry, no runtime LLM.** CI fails on known analytics, crash-reporting, telemetry or LLM client packages in any lockfile, Python or npm.
- **Contract freeze.** A change to the committed OpenAPI schema or to the neutral capability model needs a DECISIONS.md change in the same PR.
- **Masters are immutable.** The storage API has no update or delete for masters. Deletion is a separate, explicit maintenance command.

## Measurement
<sub>[↑↑ TOC](#table-of-contents) · [← Structural enforcement](#structural-enforcement) · [Risks →](#risks)</sub>


All device-dependent results are recorded under `bench/results/<vendor>/<model>/`.

| Metric | Phase | File |
|---|---|---|
| Delivered vs requested resolution, per configuration | 0, 1 | `phase0.csv` |
| Scan duration and file size, per configuration | 0 | `phase0.csv` |
| Job reliability over 50-scan ADF runs | 1 | `reliability.csv` |
| Render determinism | 2 | CI |
| Preset resolution across capability sets | 2 | CI |
| Deskew residual angle | 2 | `geometry.csv` |
| Blank-page precision and recall | 2 | `blank.csv` |
| OCR character accuracy, pl, de, en | 2 | `ocr.csv` |
| Files changed to add the second device, outside allowed paths | 5 | DECISIONS.md, must be zero |
| ΔE00 before and after ICC profile | 6 | `color.csv` |
| Noise vs pass count | 6 | `multipass.csv` |

## Risks
<sub>[↑↑ TOC](#table-of-contents) · [← Measurement](#measurement) · [Decisions so far →](#decisions-so-far)</sub>


- **Abstraction designed from one device.** A neutral model built only from the M283fdw will fit the M283fdw. Mitigations: synthetic capability sets from Phase 2, the extras namespace for device-specific options, and the Phase 5 zero-diff gate as the real test.
- **Lowest common denominator.** A neutral model can hide what capable devices offer. Mitigation: extras rendered generically, so nothing a device declares is unreachable.
- **No second physical device.** Without one, independence is tested only with synthetic and fake devices. See Open questions.
- **JPEG-only masters.** Some devices, possibly the reference one, return only JPEG over eSCL. The pipeline still adds value, but archival claims weaken for those devices, and the UI must say so.
- **Firmware quirks and updates.** eSCL implementations vary, and firmware updates change behaviour. Mitigation: quirks as evidence-backed data, re-probing after updates, diffing against committed fixtures.
- **Multi-pass registration.** Carriage repeatability may be too poor for useful averaging at high resolution. Measured per device before it is relied on.
- **Scope creep into document management.** Tagging, search and retention belong to Paperless-ngx. Declared out of scope.
- **Build-vs-use.** NAPS2 already covers much of the desktop use case. The justification is the service-first design, the non-destructive pipeline, and control. If Phase 0 shows little beyond what NAPS2 already uses, revisit the scope before Phase 2.

## Decisions so far
<sub>[↑↑ TOC](#table-of-contents) · [← Risks](#risks) · [Open questions →](#open-questions)</sub>


To be moved to DECISIONS.md.

| ID | Decision | Rationale |
|---|---|---|
| D-001 | Accept each device's hardware envelope; quality comes from software | No client can change a sensor's limits. |
| D-002 | eSCL first, implemented natively behind the backend interface; SANE second; WSD and vendor protocols as plugins when justified | eSCL is driverless and widely implemented, with no native dependencies. SANE reaches USB and legacy devices. sane-airscan is the differential reference. |
| D-003 | Strict layering: device interface, backends, core, service, UI | UI and scripts share one API. Core cannot depend on a concrete backend. |
| D-004 | Non-destructive pipeline with immutable masters and versioned recipes | Re-export without rescanning, reproducibility, auditability. |
| D-005 | Python 3.12, FastAPI, Pydantic v2, Typer; React, Vite, TypeScript | Standard stack and the strongest image-processing ecosystem. |
| D-006 | Single user on the LAN; no accounts, telemetry or cloud | Personal tool; default no on social and tracking features. |
| D-007 | Typed outcomes; no silent clamping, dropping or padding | Silent failure is an architectural smell. |
| D-008 | No LLM at runtime | OCR and processing are classical and deterministic. |
| D-009 | Hosted on the always-on Linux workstation; macOS for development | The service must be reachable whenever a scanner is. |
| D-010 | Device independence: capability-driven behaviour, intent presets, quirks as data, conformance-tested support | Not locked to the current scanner; device behaviour is visible and evidence-backed instead of buried in code. |

## Open questions
<sub>[↑↑ TOC](#table-of-contents) · [← Decisions so far](#decisions-so-far)</sub>


1. Does the reference device's eSCL offer a lossless format (PNG, TIFF, raw)? If only JPEG, is the compression factor honoured? Does LEDM offer uncompressed output?
2. Which optional adjustments (brightness, contrast, sharpen, threshold, blank-page detection) does the reference device declare, and are they hardware or firmware post-processing? The default is to turn them off and do the work in the pipeline.
3. What is the reference device's real resolution set per source and colour mode, and is 1200 dpi native in both axes on the flatbed?
4. Is a second physical scanner available for the Phase 5 gate, ideally another vendor or a USB device reached through SANE? If not, how far do synthetic and fake devices go as a substitute?
5. Does the reference device support more than one scan region per job?
6. Should scans started from a device's front panel enter zxanner, for example through scan-to-network-folder into a watched inbox per device?
7. Is Paperless-ngx (or another document system) a real destination, or is a local folder enough?
8. Should the UI be a PWA, so you can scan from a phone on the LAN?
9. Should the repository stay private, or become open source after Phase 1? Device independence makes community-contributed device profiles and quirks a real option.
10. When to split out DECISIONS.md and write CLAUDE.md: now, or once Phase 0 lands?
