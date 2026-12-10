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

### D-014. The shape of the neutral capability model

*Date:* 2026-12-10. *Status:* provisional.

- Lengths are millimetres. eSCL counts in 1/300 inch and SANE in millimetres; each backend converts at
  its edge.
- A source declares one or more *profiles*: colours, formats and resolutions valid in any combination
  with each other. A device whose resolutions depend on the colour mode declares several.
- Adjustments and extras share one typed option vocabulary (number, bool, choice), which is all the UI
  needs to draw a control.
- A `DeviceId` is made of the backend, make, model and serial number or UUID. The firmware version is
  left out, although the design lists it: an update would orphan the ICC profiles and measurements kept
  for the device. Quirks still match on firmware.
- Two codes the design's list lacks: `multiple_regions_unsupported`, and typed delivery warnings for a
  wrong size, colour mode or format beside the wrong resolution.

### D-015. Structural checks are one script, not import-linter

*Date:* 2026-12-10. *Status:* provisional.

The design names import-linter for the layering. `tools/checks/structure.py` does it instead, together
with the vendor names, the dependency allowlists and the forbidden packages. It finds backends by their
entry point, so a new backend is checked without being listed anywhere, which is what the zero-diff gate
of phase 5 needs; import-linter would want each one named in its contracts.

### D-016. Tesseract directly, and PDF/A without Ghostscript

*Date:* 2026-12-10. *Status:* provisional.

The design names ocrmypdf. zxanner asks Tesseract for a text-only page and lays it over the image
itself, and writes PDF/A-2b itself. That keeps the output a pure function of the document (ocrmypdf and
Ghostscript stamp times and versions into the file), embeds an untouched JPEG master as it is, and drops
two heavy dependencies. What it gives up is ocrmypdf's handling of arbitrary PDFs, which zxanner does not
need: it makes every page itself. CI checks the PDF/A of every kind of page with veraPDF.

### D-017. The API lives under `/api`

*Date:* 2026-12-10. *Status:* provisional.

The design writes the paths from the root (`/devices`, `/scans`). They are served under `/api`, so that the
web UI, served by the same service, can have addresses of its own without the two getting in each other's
way. The service listens on this machine only unless told otherwise, asks for no password (D-006), and
refuses requests made under a host name it does not know, so that a web page cannot reach it by DNS
rebinding.

### D-018. FastAPI stays below 0.142

*Date:* 2026-12-10. *Status:* provisional.

Since 0.142 FastAPI depends on `opentelemetry-api`. That package only defines an interface and sends
nothing by itself, but the rule that no telemetry package appears in a lockfile (D-006) has no exceptions,
and making one is the owner's decision. The cost is missing FastAPI's later fixes. The alternatives are an
exception for this one package, or Starlette without FastAPI.

### D-019. The contract is two committed files

*Date:* 2026-12-10. *Status:* provisional.

`docs/openapi.json` (the API) and `docs/capabilities.schema.json` (the neutral capability model) are
generated from the code and committed. CI fails when they are stale, and when one changes in a pull
request that does not touch this file. The first version covers what the design sketches, with these
additions: `devices/connect`, `devices/{id}/suggest`, `/validate` and `/preview`, `jobs/{id}/resume`,
`pages/{id}/photos` and `/split`, `documents/{id}/turn-over` and `/finish-duplex`, `exports`,
`destinations`, `recipes` and `stages`. They exist so that the UI needs no knowledge of its own.

`POST /documents` takes `duplex`, so that the command line can begin a two-sided stack through the API as
it does by itself.

Releases before 1.0.0 may change the contract; each change is recorded here.

### D-020. Adding the SANE backend changed nothing outside it

*Date:* 2026-12-10. *Status:* accepted as the software part of the phase 5 gate.

`tools/checks/zero-diff.sh 5aac8bd^ 5aac8bd` (the merge of the SANE backend, #96):

> 30 file(s) changed within packages/zxanner-sane/ devices/ fixtures/ and the lockfile, 0 outside

Core, service, command line and UI were not touched, and the conformance suite, layering, vendor and
dependency checks covered the new backend without being told of it. What this does not show: both sets of
fixtures were made up by the same hand as the backends. The gate is complete only with a second physical
device (#47, open question 4).

The backend runs SANE's `scanimage` rather than binding to its library. It leaves scanners that SANE
reaches through `sane-airscan` to the eSCL backend.

### D-021. A device profile is a table fitted to the target, judged on patches it has not seen

*Date:* 2026-12-10. *Status:* provisional.

The design asks for ICC profiles from an IT8 target without saying how. A polynomial from device RGB to the
space under L\*a\*b\* is fitted to the 264 colour patches; its degree, its bend and its damping are those that
do best on patches left out of the fit. It is written as an ICC 2.4 input profile with a table of 33³ nodes and
applied by LittleCMS. The figure to go by is `held_out_mean`, the mean CIEDE2000 on patches that had no part in
the profile, since any table can be made to fit the patches it was made from.

The contract gains `pages/{id}/target` and `/profile`, and `devices/{id}/profiles`. Colour conversion works in
8 bits a channel; a 16-bit page loses the rest, and its report says so.

### D-022. Averaging is a stage that names its scans; descreening is one filter

*Date:* 2026-12-10. *Status:* provisional.

Several passes become one page whose recipe begins with `average`, which holds the ids of the other scans. All of
them stay as masters, so the averaging can be undone or done again, and maintenance counts them as used. Passes are
laid over each other by one movement fitted to the whole page; one that still disagrees by more than half a pixel
is left out, and if none fits the page goes through with `not_repeatable`, which answers the design's worry about
carriages that do not repeat.

Descreening is a low-pass filter set by the screen it finds. Taking out the peaks of the spectrum one by one was
built and measured, and did worse at every setting. What is left beats the best plain blur by 3 to 11 % on made-up
prints (`descreen.csv`): a modest gain, whose real use is that nobody has to find the blur.

The contract gains `passes` in `POST /scans` and `POST /documents/{id}/combine`.

### D-023. A device is taken at its word, but not for everything

*Date:* 2026-12-10. *Status:* provisional.

A review found places where a real device's habits would have been read as failures, or its offers taken up though
nothing could be done with them.

- **Raw pixels are not offered.** eSCL's `application/octet-stream` has no header that says how large or deep the
  image is. It is left out of the capabilities, like a colour mode nobody knows. The probe still records it.
- **A PDF comes after any image** when zxanner chooses, since a device may put a whole stack into one. Asked for by
  name it is still delivered, with the warning `delivered_several_pages` when it holds more than one.
- **A scan from the glass is complete with its last page.** What the device answers afterwards is logged and no more.
  A feeder is different: there the status tells a jam from the end of the stack, so an answer that cannot be
  read still ends the job as failed, with its pages kept.
- **An answer has to end:** 4 MB for XML, 1.2 GB for a page, unpacked, and 15 minutes.

### D-024. A failed job keeps what the device said

*Date:* 2026-12-10. *Status:* provisional.

`detail` is for people and `state` for programs; neither says what a device really answered, which is the first
thing to look at when one behaves unexpectedly. The contract gains `backend_detail` in a job: for eSCL the HTTP
status, the address and the first 500 characters of the answer. It is free in form, because it belongs to the
backend, and nothing may depend on it. It is also in the log, which stays on the machine.

`GET /health` answers 503 when scans could not be kept or found again: an index that cannot be read, a folder that
cannot be written to, less than 200 MB left. The events of a job end for every job that has ended, also one that a
crash or another process closed, if need be with its last state alone.

### D-025. Everything that comes in has an end

*Date:* 2026-12-10. *Status:* provisional.

There are no accounts (D-006), so whoever reaches the service can ask it for anything; a mistake or a hostile page
must not be able to use up the machine or spoil what is stored. The contract gains these limits, all far above any
real use:

| What | Limit |
|---|---|
| A request's body | 4 MB, else 413 `too_large` |
| An image | 400 million pixels, more than A3 at 1200 dpi, else `page_undecodable` |
| Pages in one request; stages in a recipe; regions in a scan | 5000; 50; 32 |
| Jobs that one request becomes | 64 |
| What *Extract* cuts out | The page's diagonal, else it does nothing and says `larger_than_page` |

Numbers are numbers: `NaN` and infinity are refused, since JSON cannot hold them and what contained one could
never be read again. Recipes and presets are stored only if the file gives the same back. A stored record that
cannot be read is left out of lists and named in the log.

An export renders and packs a few pages at a time, fewer the larger they are, so its memory depends on the size of
a page and not on their number. Each page of a TIFF has the compression and the profile that suit it.

### D-026. One stream for a scan, and a claim only on one's own

*Date:* 2026-12-10. *Status:* provisional.

A browser opens six connections to a service. A scan of sixteen passes was sixteen jobs with a stream each, so
nothing else got through, the button to cancel included, and closing the page let go of only those that had one.
The contract gains `GET /events?job=…&job=…`, the events of several jobs in one stream that ends with the last;
`owner` claims them all. `GET /jobs/{id}/events` stays as it is.

The page claims the jobs that its tab has started, and only watches others. What a scan still needs (going on,
the other side, averaging) is worked out from the jobs and documents that the service has, so it is there after a
reload, in another tab, or another day. Averaging several passes takes one region, since they become one page.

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
