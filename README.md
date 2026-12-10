# zxanner

A customisable scanning service and UI, independent of the scanner it talks to.

zxanner has three layers: device backends that talk to scanners (eSCL first), a local HTTP service
that runs scan jobs and a non-destructive image pipeline, and a web UI that only calls the service's
API. Every limit, option and default comes from the capabilities the device declares at runtime.

- [Design](docs/DESIGN.md)
- [Decisions](docs/DECISIONS.md)
- [Scanning from the web page](docs/GUIDE.md)
- [Running the service](docs/DEPLOY.md)
- [Probing a scanner](docs/PROBING.md)
- [Adding a device or a backend](docs/ADDING-A-DEVICE.md)
- [Release notes](release-notes/)

![The scan view](docs/images/scan.png)

**Status:** 0.6.0 does everything the [design](docs/DESIGN.md) asks for in software: scanning through eSCL and SANE,
processing, export, a service, a command line and a web page. It has been built against synthetic scanners only.
**No real scanner has been verified yet**; that is the next step.

## Use

`zx serve` runs the service with its web page at `http://localhost:8420`. Or from the command line:

```sh
uv run zx devices                                         # scanners on the network
uv run zx caps 192.168.1.20                               # everything one declares
uv run zx scan 192.168.1.20 --preset contract --export ~/Documents
uv run zx scan 192.168.1.20 --source flatbed --resolution 300 --name "Letter"
uv run zx duplex 192.168.1.20                             # both sides, turning the stack if need be
uv run zx split 192.168.1.20 --export ~/Pictures          # several photos on the glass
uv run zx export <document> --format pdfa --ocr pl,de,en
```

Scans are kept in `~/.local/share/zxanner` (`--data` or `$ZXANNER_DATA` to change it): every page exactly
as the scanner delivered it, and documents that refer to pages. Processing never changes a page, so a
document can be exported again with another recipe. Searchable output needs
[Tesseract](https://tesseract-ocr.github.io) with its language data.

What is left out of `zx scan` comes from the preset, or is chosen from what the scanner declares. A
request it does not support is refused with the nearest supported values. With no scanner at hand, run a
fake one: `uv run fake-scanner synthetic/flatbed-adf`, then `uv run zx scan localhost:9095`.

`config.yaml` in the data directory can name destinations for exports and scanners to always look for:

```yaml
devices: [192.168.1.20]
destinations:
  archive: /mnt/archive/scans   # the first is the default
  paperless: /srv/paperless/consume
```

## Development

Needs [uv](https://docs.astral.sh/uv/); it fetches Python 3.12 itself.

```sh
make setup   # install the workspace and the git hooks
make check   # lint, types and tests: what CI runs
make fmt     # fix formatting
make ui      # build the web UI into the service; needs Node 22
make e2e     # the UI and the service together, in a browser, against fake scanners
```

| Package | What it is |
|---|---|
| `packages/zxanner-device` | The backend interface, capability model, validation, quirks |
| `packages/zxanner-escl` | The eSCL backend |
| `packages/zxanner-sane` | The SANE backend, for USB and older scanners |
| `packages/zxanner-core` | Image pipeline, storage, presets |
| `packages/zxanner-service` | The HTTP service |
| `packages/zxanner-cli` | The `zx` command |
| `ui` | The web UI: React, Vite, TypeScript |

To work on the UI, run `uv run zx serve` and, in `ui/`, `npm run dev`.

Work goes through issue branches (`<issue>-<kind>-<slug>`) and pull requests into the open release
branch, `dev-<version>`. `main` moves only by fast-forward to a finished release branch.
