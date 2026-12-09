# zxanner. Decisions

Each decision has an ID that code, issues and the [design](DESIGN.md) refer to. An entry is never
rewritten: a later decision supersedes it, and says so in both. A change to the committed OpenAPI
schema or to the neutral capability model needs an entry here in the same pull request.

Format of a new entry: `### D-NNN. <decision>`, then *Date*, *Status* (accepted, provisional,
superseded by D-NNN) and the rationale. *Provisional* marks a default chosen to keep going, which the
owner has not confirmed yet.

## Decisions

### D-001. Accept each device's hardware envelope; quality comes from software

*Date:* 2026-12-01. *Status:* accepted.

No client can change a sensor's limits.

### D-002. eSCL first, implemented natively behind the backend interface; SANE second; WSD and vendor protocols as plugins when justified

*Date:* 2026-12-01. *Status:* accepted.

eSCL is driverless and widely implemented, with no native dependencies. SANE reaches USB and legacy devices. sane-airscan is the differential reference.

### D-003. Strict layering: device interface, backends, core, service, UI

*Date:* 2026-12-01. *Status:* accepted.

UI and scripts share one API. Core cannot depend on a concrete backend.

### D-004. Non-destructive pipeline with immutable masters and versioned recipes

*Date:* 2026-12-01. *Status:* accepted.

Re-export without rescanning, reproducibility, auditability.

### D-005. Python 3.12, FastAPI, Pydantic v2, Typer; React, Vite, TypeScript

*Date:* 2026-12-01. *Status:* accepted.

Standard stack and the strongest image-processing ecosystem.

### D-006. Single user on the LAN; no accounts, telemetry or cloud

*Date:* 2026-12-01. *Status:* accepted.

Personal tool; default no on social and tracking features.

### D-007. Typed outcomes; no silent clamping, dropping or padding

*Date:* 2026-12-01. *Status:* accepted.

Silent failure is an architectural smell.

### D-008. No LLM at runtime

*Date:* 2026-12-01. *Status:* accepted.

OCR and processing are classical and deterministic.

### D-009. Hosted on the always-on Linux workstation; macOS for development

*Date:* 2026-12-01. *Status:* accepted.

The service must be reachable whenever a scanner is.

### D-010. Device independence: capability-driven behaviour, intent presets, quirks as data, conformance-tested support

*Date:* 2026-12-01. *Status:* accepted.

Not locked to the current scanner; device behaviour is visible and evidence-backed instead of buried in code.

### D-011. One `uv` workspace, one version

*Date:* 2026-12-10. *Status:* provisional.

Every Python package lives in one `uv` workspace with one lockfile and one shared version. The
packages are released together, and the layering between them is checked by CI rather than by separate
repositories or versions.

### D-012. Releases follow the phases

*Date:* 2026-12-10. *Status:* provisional.

| Release | Phases | Contents |
|---|---|---|
| 0.1.0 | 0 and 1 | Probe tool, device layer, eSCL backend, fake scanner, conformance suite, CLI |
| 0.2.0 | 2 | Storage, recipes, stages, presets, workflows |
| 0.3.0 | 3 | Service, OpenAPI contract, deployment |
| 0.4.0 | 4 | Web UI |
| 0.5.0 | 5 | SANE backend |
| 0.6.0 | 6 | ICC profiling, multi-pass averaging, descreening |

### D-013. Software first, hardware gates apart

*Date:* 2026-12-10. *Status:* provisional.

The design lets phase N+1 start only after phase N's gate has passed. The parts of the gates that need
a real scanner are tracked as issues of their own, and development goes on against synthetic devices
meanwhile. Each release's notes say which hardware gates are still open. Until the reference device is
probed, no quirk, profile or measurement claims to describe it: synthetic fixtures are marked
`synthetic` in their metadata and live under `fixtures/synthetic/`.

## Open questions

The design's [open questions](DESIGN.md#open-questions), what answers each, and the default in use
until then.

| # | Question | Answered by | Default until then |
|---|---|---|---|
| 1 | Lossless formats over eSCL on the reference device | Phase 0 probe | Read from the capabilities; nothing assumed |
| 2 | Which adjustments it declares, and whether they are post-processing | Phase 0 probe | Not sent unless asked for; the pipeline does the work |
| 3 | Its real resolutions per source and colour mode | Phase 0 probe | Read from the capabilities; nothing assumed |
| 4 | A second physical scanner | Owner | Synthetic and fake devices only |
| 5 | Several regions per job on the reference device | Phase 0 probe | One job per region unless declared |
| 6 | Scans started from the front panel | Owner | Out of scope |
| 7 | Paperless-ngx as a destination | Owner | A local folder; a consume folder works as one |
| 8 | UI as a PWA | Owner | Responsive layout, no service worker |
| 9 | Private or open source | Owner | Private |
| 10 | When to split out this file | Done | |
