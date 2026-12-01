# zxanner. A Customisable Scanning Service and UI

Status: Draft v0.1, preliminary  
Date: 2026-12-01  
Owner: Wacek  
Companion docs: DECISIONS.md, CLAUDE.md (not yet written, see Open questions)  
Target device: HP Color LaserJet Pro MFP M283fdw

## Table of Contents

- [Summary](#summary)
- [Motivation](#motivation)
- [Hardware envelope](#hardware-envelope)
- [Prior art and positioning](#prior-art-and-positioning)
- [Goals](#goals)
- [Non-goals](#non-goals)
- [Architecture](#architecture)
  - [Components](#components)
  - [Repository layout](#repository-layout)
  - [Protocol layer](#protocol-layer)
  - [Device model and capability validation](#device-model-and-capability-validation)
  - [Job lifecycle](#job-lifecycle)
  - [Image pipeline](#image-pipeline)
  - [Workflows](#workflows)
  - [Storage model](#storage-model)
  - [Service API](#service-api)
  - [UI](#ui)
- [Phases](#phases)
  - [Phase 0. Probe and measure](#phase-0-probe-and-measure)
  - [Phase 1. Protocol library and CLI](#phase-1-protocol-library-and-cli)
  - [Phase 2. Core pipeline and storage](#phase-2-core-pipeline-and-storage)
  - [Phase 3. Service](#phase-3-service)
  - [Phase 4. UI](#phase-4-ui)
  - [Phase 5. Quality extensions](#phase-5-quality-extensions)
- [Structural enforcement](#structural-enforcement)
- [Measurement](#measurement)
- [Risks](#risks)
- [Decisions so far](#decisions-so-far)
- [Open questions](#open-questions)

<sub>**Navigation:** ↑↑ table of contents · ↑ parent section · ← previous at this level · ↓ subsection · next at this level →</sub>

## Summary
<sub>[↑↑ TOC](#table-of-contents) · [Motivation →](#motivation)</sub>


zxanner is a scanning application for the HP Color LaserJet Pro MFP M283fdw, built to replace HP Easy Scan. It has three layers: a protocol library that talks to the scanner over the network, a local HTTP service that runs scan jobs and an image pipeline, and a web UI that only calls the service API.

The scanner's optical limits are fixed and accepted (D-001). zxanner does not try to get better raw images than the sensor delivers. What it improves is everything around the sensor: it exposes every setting the device actually supports, keeps the least-processed data the device can return, and runs a non-destructive, reproducible processing pipeline with presets, batch workflows and typed error reporting.

## Motivation
<sub>[↑↑ TOC](#table-of-contents) · [← Summary](#summary) · [Hardware envelope →](#hardware-envelope)</sub>


HP Easy Scan is limited and limiting. It hides device settings, applies processing you cannot inspect or undo, offers few workflow options, and has no API. The goal is an application whose quality comes from its software: customisable, scriptable, inspectable, and pleasant to use for repeated tasks such as contracts, receipts, multi-page ADF batches, two-sided documents and photo archiving.

No driver work is needed. The M283fdw supports eSCL (Apple AirScan, Mopria), which is HTTP plus XML on the local network. The sane-airscan project lists the M283fdw as working in eSCL mode.

## Hardware envelope
<sub>[↑↑ TOC](#table-of-contents) · [← Motivation](#motivation) · [Prior art and positioning →](#prior-art-and-positioning)</sub>


From HP's published specifications. These set the hard limits of the project.

| Property | Value | Consequence |
|---|---|---|
| Sensor | Contact Image Sensor (CIS) | Shallow depth of field. Book gutters and 3D objects will be soft. |
| Flatbed optical resolution | up to 1200 dpi | Archival and photo work on the flatbed only. |
| ADF optical resolution | up to 300 dpi, colour and mono | ADF is for documents, not photos. |
| Duplex ADF scanning | no | Two-sided originals need a manual-duplex workflow. |
| Colour depth | 24-bit colour, 8-bit grey | No 48-bit or 16-bit-per-channel output. No infrared dust removal. |
| Flatbed max size | 215.9 x 297 mm | A4 or Letter. |
| ADF size range | 102 x 152 mm to 215.9 x 355.6 mm | Receipts smaller than 102 x 152 mm must go on the flatbed. |
| ADF capacity | 50 sheets | Batch size limit. |

Which formats, colour modes, resolutions and adjustments the device's eSCL implementation actually offers is unknown until the Phase 0 probe. The spec sheet lists JPG, RAW (BMP), PNG, TIFF and PDF as scan file formats, but that describes HP's software, not necessarily what eSCL returns.

## Prior art and positioning
<sub>[↑↑ TOC](#table-of-contents) · [← Hardware envelope](#hardware-envelope) · [Goals →](#goals)</sub>


This is a build-your-own-tool decision, and the alternatives are good. They are listed honestly.

- **NAPS2** is an open-source desktop scanning app (Windows, macOS, Linux) and a .NET SDK. It supports eSCL natively and has profiles, deskew, OCR and PDF export. For desktop use it covers much of what zxanner wants.
- **scanservjs** is a Node web UI over SANE. It runs `scanimage` and offers source selection, resolution, cropping, OCR via Tesseract and an OpenAPI description. It does little image processing and is limited to what `scanimage` exposes.
- **sane-airscan** is a C SANE backend for eSCL and WSD. It is the reference implementation for driverless scanning on Linux.
- **VueScan** is a commercial app with deep scanner control, mostly valuable for film and high-end scanners whose hardware has more to expose.
- **Paperless-ngx** is document management downstream of scanning. It is a possible destination, not a competitor.

What zxanner adds relative to these:

- service first: a typed HTTP API that the UI, scripts and other tools all use equally
- a non-destructive pipeline in which immutable masters plus versioned recipes produce outputs reproducibly, so a scan can be re-exported with different settings without rescanning
- typed outcomes everywhere a silent clamp or drop would hide information
- measured quality claims (noise, colour error, deskew residual) instead of asserted ones
- workflows Easy Scan lacks: manual duplex, preview and region selection, multi-photo splitting, presets

Why not build on NAPS2: it is .NET and desktop-first, and the goal here is an always-on service with a web UI in the standard Python and TypeScript stack. NAPS2 remains a useful reference for eSCL quirks, since its changelog records fixes for device-specific eSCL behaviour.

## Goals
<sub>[↑↑ TOC](#table-of-contents) · [← Prior art and positioning](#prior-art-and-positioning) · [Non-goals →](#non-goals)</sub>


1. A protocol library that discovers the scanner, reads its capabilities, runs scan jobs from flatbed and ADF, and reports status, with no native dependencies.
2. Validation of every scan request against the device's declared capabilities before it is sent, with typed rejection reasons.
3. A local service with an OpenAPI-described HTTP API, a single-device job queue and live progress events.
4. A non-destructive image pipeline with geometry, tone, cleanup, OCR and output stages, driven by versioned recipes.
5. Presets that bundle device settings, a recipe and an output target, for example Receipt, Contract, Photo archival.
6. A web UI covering preview, region selection, scanning, page review and reordering, and export, with no capability the API lacks.
7. Batch workflows: ADF batches, manual duplex with automatic interleaving, multi-photo flatbed splitting.
8. Measured quality: each quality-oriented stage ships with a metric and a recorded result.

## Non-goals
<sub>[↑↑ TOC](#table-of-contents) · [← Goals](#goals) · [Architecture →](#architecture)</sub>


- Exceeding the hardware envelope. No claims of resolution, bit depth or dynamic range the sensor does not have.
- Reimplementing printer drivers or printing.
- Document management (tagging, search, retention). Paperless-ngx exists, and zxanner can deliver to it.
- Multi-user accounts, remote internet access, telemetry, analytics or cloud sync. The service is for a single user on the LAN (D-006).
- An LLM at runtime. No model ranks, classifies, names or edits scans (D-008). OCR is classical Tesseract.
- Supporting arbitrary scanners in v1. The protocol layer is generic eSCL, so other devices may work, but only the M283fdw is tested.
- WSD (WS-Scan) support, unless Phase 0 shows that eSCL is missing something WSD provides.

## Architecture
<sub>[↑↑ TOC](#table-of-contents) · [← Non-goals](#non-goals) · [↓ Components](#components) · [Phases →](#phases)</sub>


### Components
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [Repository layout →](#repository-layout)</sub>


```
┌─────────────┐   HTTP/JSON + SSE   ┌──────────────────────────────┐   eSCL (HTTP/XML)   ┌──────────┐
│  Web UI     │ ──────────────────▶ │  zxanner service (FastAPI)   │ ──────────────────▶ │  M283fdw │
│ React/Vite  │                     │  job queue · events · API    │                     └──────────┘
└─────────────┘                     │            │                 │
┌─────────────┐                     │  zxanner core                │
│  CLI (zx)   │ ──── same API ────▶ │  pipeline · storage · presets│
└─────────────┘                     │            │                 │
                                    │  zxanner-escl (protocol)     │
                                    └──────────────────────────────┘
```

Layering is strict (D-003). `zxanner-escl` knows nothing about images or storage. `core` knows nothing about HTTP. The UI has no privileged path into the service, and the CLI can run either in-process or against the API.

### Repository layout
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Components](#components) · [Protocol layer →](#protocol-layer)</sub>


```
zxanner/
  packages/
    zxanner-escl/            protocol only: httpx, zeroconf, pydantic, lxml
      zxanner_escl/
        discovery.py         mDNS _uscan._tcp / _uscans._tcp
        models.py            Capabilities, ScanSettings, ScannerStatus, JobInfo
        client.py            capabilities, status, create job, next document, cancel
        validate.py          request vs capabilities, typed rejections
        xml.py               eSCL XML (de)serialisation
    zxanner-core/            pipeline, storage, presets; numpy, opencv, pillow, ocrmypdf, pikepdf
      zxanner_core/
        storage.py           masters, recipes, derived cache
        recipe.py            typed stage list, versioned
        stages/              geometry, tone, cleanup, ocr, output
        workflows/           adf_batch, manual_duplex, photo_split, multipass
        presets.py
    zxanner-service/         FastAPI app, job queue, SSE
    zxanner-cli/             Typer CLI "zx"
  ui/                        React + Vite + TypeScript
  tools/
    probe/                   Phase 0 scripts
    fake-escl/               fixture-replay eSCL server for tests
  fixtures/
    m283fdw/                 recorded capabilities, status and job exchanges
  bench/
    results/                 recorded measurements, committed
  docs/
    DESIGN.md
    DECISIONS.md
  CLAUDE.md
```

### Protocol layer
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Repository layout](#repository-layout) · [Device model and capability validation →](#device-model-and-capability-validation)</sub>


eSCL is a small REST protocol. The calls zxanner needs, to be confirmed against the device in Phase 0:

| Operation | Request | Notes |
|---|---|---|
| Discover | mDNS `_uscan._tcp`, `_uscans._tcp` | TXT records give the base path (usually `/eSCL`) and UUID. Manual IP config as fallback. |
| Capabilities | `GET /eSCL/ScannerCapabilities` | Per input source: resolutions, colour modes, formats, size limits, optional adjustments. |
| Status | `GET /eSCL/ScannerStatus` | Scanner state, ADF state (loaded, empty, jam), active jobs. |
| Create job | `POST /eSCL/ScanJobs` with `ScanSettings` XML | Returns `201` and the job URL in `Location`. `503` when busy. |
| Fetch page | `GET {job}/NextDocument` | One page per call. `404` means no more pages. |
| Cancel | `DELETE {job}` | Also needed to clean up after client-side failure. |

`ScanSettings` covers input source (platen or feeder), colour mode, X and Y resolution, scan regions in 1/300 inch units, document format, and optional elements such as brightness, contrast, sharpen, threshold, compression factor and blank-page detection. Optional elements are sent only if the capabilities declare them.

HP's own LEDM protocol (used by HPLIP and HP Smart) is probed in Phase 0. It is used only if it offers something eSCL does not, most likely uncompressed output (D-002 consequence).

### Device model and capability validation
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Protocol layer](#protocol-layer) · [Job lifecycle →](#job-lifecycle)</sub>


Capabilities are parsed into a typed model once per session and cached. Every scan request is validated against it before submission. Nothing is silently clamped or rounded (D-007).

```python
class Rejection(StrEnum):
    SOURCE_UNAVAILABLE        = "source_unavailable"         # e.g. feeder not present
    RESOLUTION_UNSUPPORTED    = "resolution_unsupported"     # 600 dpi requested on ADF
    COLOR_MODE_UNSUPPORTED    = "color_mode_unsupported"
    FORMAT_UNSUPPORTED        = "format_unsupported"
    REGION_OUT_OF_BOUNDS      = "region_out_of_bounds"
    REGION_BELOW_MINIMUM      = "region_below_minimum"       # ADF minimum size
    ADJUSTMENT_UNSUPPORTED    = "adjustment_unsupported"     # brightness not declared
```

A rejection carries the offending field, the requested value and the nearest supported values, so the UI can offer a one-click fix instead of guessing.

After each page arrives, the delivered image is checked against the request: pixel dimensions against resolution and region, and channel count against colour mode. A mismatch is reported as a typed warning (`DELIVERED_RESOLUTION_MISMATCH` and similar), never accepted silently. Other eSCL clients have hit devices that quietly deliver a different resolution from the one requested.

### Job lifecycle
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Device model and capability validation](#device-model-and-capability-validation) · [Image pipeline →](#image-pipeline)</sub>


```
requested → validated → submitted → receiving(page n) → completed
     │           │            │              │
     └ rejected  └ rejected   └ busy/error   └ adf_empty · adf_jam · cancelled · device_error · timeout
```

- The service owns one queue per device and serialises jobs. A second request while one is running returns a typed `busy` with queue position. It never fails opaquely.
- Every terminal state is explicit. A job never ends in an unknown state. If the client loses the connection, it issues `DELETE` on the job and records `cancelled_by_client`.
- Device sleep is handled with a wake-and-retry policy that has a bounded retry count and a recorded outcome.

### Image pipeline
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Job lifecycle](#job-lifecycle) · [Workflows →](#workflows)</sub>


The pipeline is non-destructive (D-004).

- A **master** is the page exactly as the device delivered it, stored immutably with the request, the capabilities snapshot and the timestamps.
- A **recipe** is an ordered, versioned list of typed stages with parameters.
- An **output** is `render(master, recipe)`, cached under a hash of both. Changing a recipe re-renders and never rescans.
- Rendering is deterministic. The same master and recipe produce byte-identical output, and this is tested.

Candidate stages:

| Group | Stage | Notes |
|---|---|---|
| Geometry | crop (manual), auto-crop to content, deskew, rotate, auto-orient | Auto-orient via Tesseract orientation detection. |
| Geometry | photo split | Detect several photos on one flatbed scan, crop each, deskew each. |
| Tone | levels, curves, white point, gamma | Applied in linear light where it matters. |
| Colour | assign ICC device profile, convert to sRGB or Display P3 | Profile built from an IT8 target scan (Phase 5). |
| Document | adaptive binarisation (Sauvola), background whitening, despeckle | For text documents. |
| Print | descreen | Removes halftone moiré from scanned print. |
| Noise | multi-pass averaging | N flatbed scans of the same region, registered and averaged (Phase 5). |
| Pages | blank-page detection | Flags pages for review and never drops them silently. |
| Text | OCR text layer | ocrmypdf and Tesseract, languages pl, de, en. |
| Output | PDF, PDF/A, TIFF, PNG, JPEG | Lossless image embedding in PDF where the master allows it. XMP records preset, recipe hash and device settings. |

The quality of the master depends on what the device can return. If eSCL offers only JPEG, every master is already lossy and the pipeline cannot undo that. Phase 0 settles this (Open question 1).

### Workflows
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Image pipeline](#image-pipeline) · [Storage model →](#storage-model)</sub>


- **Preview and region.** A fast low-resolution flatbed preview, region selection in the UI, then a final scan of only that region at the target resolution.
- **ADF batch.** Pages stream into a document as they arrive, with live thumbnails. An empty or jammed ADF mid-batch is a typed, resumable state, not a failed job.
- **Manual duplex.** Scan the fronts, flip the stack, scan the backs, then interleave automatically. Back pages are reversed by default, and this is configurable. If the front and back counts differ, the result is a typed `DUPLEX_COUNT_MISMATCH` with both counts. It is never padded silently.
- **Photo split.** One flatbed scan, several photos detected, each saved as its own output.
- **Multi-pass.** N repeated flatbed scans of one region, registered and averaged, with the measured noise reduction reported alongside the result.

### Storage model
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Workflows](#workflows) · [Service API →](#service-api)</sub>


Plain files plus SQLite, under one data directory.

```
data/
  masters/<page-id>.<ext>        immutable
  masters/<page-id>.json         request, capabilities snapshot, delivery check
  documents/<doc-id>.json        ordered page refs, recipe per page or per document
  presets/<name>.yaml            versioned
  derived/<hash>.<ext>           cache, safe to delete
  zxanner.sqlite                 index: jobs, pages, documents, events
```

Exports go to configurable destinations. A local folder comes first. A Paperless-ngx consume folder is just another folder.

### Service API
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Storage model](#storage-model) · [UI →](#ui)</sub>


A sketch. The OpenAPI schema is generated from Pydantic models and committed as the contract.

```
GET    /devices                          discovered and configured devices
POST   /devices/discover
GET    /devices/{id}/capabilities
GET    /devices/{id}/status

POST   /scans                            ScanRequest or preset name → Job, or typed rejection
GET    /jobs/{id}
DELETE /jobs/{id}
GET    /jobs/{id}/events                 SSE: page_received, delivery_warning, state_changed

GET    /pages/{id}/master
GET    /pages/{id}/render?recipe=…       derived image, cached
POST   /documents                        assemble pages
PATCH  /documents/{id}                   reorder, rotate, set recipe
POST   /documents/{id}/export            format + destination → export record

GET    /presets
PUT    /presets/{name}
```

Errors use one envelope: `{kind, code, detail, field?, requested?, supported?}`. The `code` values are the typed enums above, so callers can match on them.

### UI
<sub>[↑↑ TOC](#table-of-contents) · [↑ Architecture](#architecture) · [← Service API](#service-api)</sub>


React, Vite and TypeScript, served by the service.

- A capabilities-driven settings panel, built from the device's declared capabilities rather than a hard-coded list.
- A preview canvas with region selection and zoom to real pixels.
- A page strip with drag-to-reorder, rotate, delete and per-page recipe override.
- A recipe editor with before and after comparison, live on a downscaled proxy and exact on export.
- Preset management.
- Job and event log, with typed errors shown with their fix suggestions.
- Usable from a phone on the LAN (responsive layout, possibly a PWA, see Open questions).

## Phases
<sub>[↑↑ TOC](#table-of-contents) · [← Architecture](#architecture) · [↓ Phase 0. Probe and measure](#phase-0-probe-and-measure) · [Structural enforcement →](#structural-enforcement)</sub>


Each phase ends at a gate with measurable output. Phase N+1 starts only after phase N's gate passes. No UI work before Phase 4.

### Phase 0. Probe and measure
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [Phase 1. Protocol library and CLI →](#phase-1-protocol-library-and-cli)</sub>


Scripts in `tools/probe/`, not architecture.

- Discover the device over mDNS, dump `ScannerCapabilities` and `ScannerStatus`, commit them to `fixtures/m283fdw/`.
- Record full HTTP exchanges for a test matrix: flatbed and ADF, each colour mode, each declared resolution, each declared format.
- Record fault exchanges: busy (two concurrent jobs), ADF empty, cancel mid-job, device asleep.
- Probe LEDM endpoints for formats or controls that eSCL lacks.
- Measure actual delivered resolution against requested, scan duration per configuration, file sizes, and noise on a uniform patch.

**Gate**

- Capabilities and exchanges committed as fixtures.
- `bench/results/phase0.csv` recorded.
- Open questions 1, 2, 3 and 5 answered and recorded in DECISIONS.md.

### Phase 1. Protocol library and CLI
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 0. Probe and measure](#phase-0-probe-and-measure) · [Phase 2. Core pipeline and storage →](#phase-2-core-pipeline-and-storage)</sub>


- `zxanner-escl`: discovery, typed models, validation, job lifecycle, cancel, delivery checks.
- `tools/fake-escl`: a server that replays Phase 0 fixtures and injects faults.
- CLI: `zx devices`, `zx caps`, `zx status`, `zx scan`.

**Gate**

- All fixture-replay tests pass, including every fault scenario.
- 50 consecutive real ADF scans with no hung jobs and no unknown terminal states.
- Differential check: for the same settings, zxanner and `scanimage` with sane-airscan deliver images with the same dimensions and colour mode.

### Phase 2. Core pipeline and storage
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 1. Protocol library and CLI](#phase-1-protocol-library-and-cli) · [Phase 3. Service →](#phase-3-service)</sub>


- Storage, recipes and presets.
- Stages: geometry, tone, document cleanup, blank-page detection, OCR, output.
- Workflows: ADF batch, manual duplex, photo split.
- CLI: `zx process`, `zx export`.

**Gate**

- Determinism test: re-rendering every fixture document is byte-identical.
- Deskew residual angle, blank-page precision and recall, and OCR character accuracy recorded on a labelled reference set.

### Phase 3. Service
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 2. Core pipeline and storage](#phase-2-core-pipeline-and-storage) · [Phase 4. UI →](#phase-4-ui)</sub>


- FastAPI app, per-device queue, SSE events, OpenAPI schema committed.
- CLI can target the API.

**Gate**

- Contract tests against the committed schema.
- A concurrent scan request returns typed `busy` with queue position.
- A client disconnect mid-job leads to `DELETE` on the device and a recorded `cancelled_by_client`.

### Phase 4. UI
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 3. Service](#phase-3-service) · [Phase 5. Quality extensions →](#phase-5-quality-extensions)</sub>


**Gate**

- These flows complete end to end without the CLI: preview, region, scan, review, export; ADF batch with a mid-batch jam; manual duplex; photo split; preset create and apply.

### Phase 5. Quality extensions
<sub>[↑↑ TOC](#table-of-contents) · [↑ Phases](#phases) · [← Phase 4. UI](#phase-4-ui)</sub>


- ICC profiling from an IT8 target scan.
- Multi-pass averaging with registration.
- Descreening.

**Gate**

- Colour error (mean ΔE00 on the IT8 patches) before and after profiling, recorded.
- Noise standard deviation on a uniform patch for N = 1, 2, 4 and 8 passes, recorded against the theoretical 1/√N.
- Descreen evaluated on a fixed set of printed samples, recorded.

## Structural enforcement
<sub>[↑↑ TOC](#table-of-contents) · [← Phases](#phases) · [Measurement →](#measurement)</sub>


These are enforced by CI, not by discipline.

- **Layering.** Import-linter contracts: `zxanner-escl` may not import `core`, `service`, numpy or opencv. `core` may not import FastAPI.
- **Dependency firewall.** CI fails if `zxanner-escl` gains a dependency outside its allowlist.
- **No telemetry.** CI fails on known analytics, crash-reporting or telemetry packages in any lockfile, Python or npm.
- **No runtime LLM.** CI fails on LLM client SDKs in any lockfile.
- **Contract freeze.** A change to the committed OpenAPI schema needs a DECISIONS.md change in the same PR.
- **Masters are immutable.** The storage API has no update or delete operation for masters. Deletion is a separate, explicit maintenance command.

## Measurement
<sub>[↑↑ TOC](#table-of-contents) · [← Structural enforcement](#structural-enforcement) · [Risks →](#risks)</sub>


| Metric | Phase | Where recorded |
|---|---|---|
| Delivered vs requested resolution, per configuration | 0, 1 | `bench/results/phase0.csv` |
| Scan duration and file size, per configuration | 0 | `bench/results/phase0.csv` |
| Job reliability over 50-scan ADF runs | 1 | `bench/results/reliability.csv` |
| Render determinism | 2 | CI |
| Deskew residual angle | 2 | `bench/results/geometry.csv` |
| Blank-page precision and recall | 2 | `bench/results/blank.csv` |
| OCR character accuracy, pl, de, en | 2 | `bench/results/ocr.csv` |
| ΔE00 before and after ICC profile | 5 | `bench/results/color.csv` |
| Noise vs pass count | 5 | `bench/results/multipass.csv` |

## Risks
<sub>[↑↑ TOC](#table-of-contents) · [← Measurement](#measurement) · [Decisions so far →](#decisions-so-far)</sub>


- **JPEG-only masters.** If eSCL returns only JPEG and LEDM offers nothing better, every master is lossy. The pipeline still adds value, but archival claims weaken. Phase 0 decides this.
- **Firmware quirks.** eSCL implementations vary. Expect devices that stay busy after a job, lose resolution settings or handle `NextDocument` timing oddly. The fixture-replay server and fault injection exist for this.
- **Firmware updates.** HP firmware updates can change eSCL behaviour. Mitigation: re-run the Phase 0 probe after any update and diff against the committed fixtures.
- **Multi-pass registration.** Mechanical repeatability of the CIS carriage may be too poor for useful averaging at 1200 dpi. Phase 5 measures this before relying on it.
- **Scope creep into document management.** Tagging, search and retention are Paperless-ngx's job. Declared out of scope.
- **Build-vs-use.** NAPS2 already covers much of the desktop use case. The justification is the service-first design, the non-destructive pipeline and control. If Phase 0 shows the device exposes little beyond what NAPS2 already uses, revisit the scope before Phase 2.

## Decisions so far
<sub>[↑↑ TOC](#table-of-contents) · [← Risks](#risks) · [Open questions →](#open-questions)</sub>


To be moved to DECISIONS.md.

| ID | Decision | Rationale |
|---|---|---|
| D-001 | Accept the hardware envelope; quality comes from the software | The sensor's limits cannot be changed by any client. |
| D-002 | Own eSCL client, not a SANE wrapper | Full protocol control, no native dependencies, runs on Linux and macOS. sane-airscan serves as the differential reference. LEDM only if Phase 0 justifies it. |
| D-003 | Strict layering: protocol library, core, service, UI | The UI and scripts use the same API. The protocol layer stays reusable. |
| D-004 | Non-destructive pipeline with immutable masters and versioned recipes | Re-export without rescanning, reproducibility, auditability. |
| D-005 | Python 3.12, FastAPI, Pydantic v2, Typer; React, Vite, TypeScript | Standard stack; strongest image-processing ecosystem. |
| D-006 | Single user on the LAN; no accounts, telemetry or cloud | Personal tool; default no on social and tracking features. |
| D-007 | Typed outcomes; no silent clamping, dropping or padding | Silent failure is an architectural smell. |
| D-008 | No LLM at runtime | OCR and processing are classical and deterministic. |
| D-009 | Hosted on the always-on Linux workstation; macOS for development | The service must be reachable whenever the printer is. |

## Open questions
<sub>[↑↑ TOC](#table-of-contents) · [← Decisions so far](#decisions-so-far)</sub>


1. Does the device's eSCL offer a lossless format (PNG, TIFF, raw)? If only JPEG, is the compression factor honoured? Does LEDM offer uncompressed output? This decides the master format.
2. Which optional adjustments (brightness, contrast, sharpen, threshold, blank-page detection) does the device declare, and are they hardware or firmware post-processing? The default is to turn them off and do the work in the pipeline.
3. What is the real resolution set per source and colour mode, and is 1200 dpi native in both axes on the flatbed?
4. Should scans started from the printer's front panel enter zxanner, for example through scan-to-network-folder into a watched inbox? Or is the service the only way to start a scan?
5. Does the device support more than one scan region per job, or does region selection mean one scan per region?
6. Is Paperless-ngx (or another document system) a real destination, or is a local folder enough?
7. Should the UI be a PWA, so you can scan from a phone on the LAN?
8. Should the repository stay private, or become open source after Phase 1?
9. When to split out DECISIONS.md and write CLAUDE.md: now, or once Phase 0 lands?
