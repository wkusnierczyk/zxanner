# zxanner

A customisable scanning service and UI, independent of the scanner it talks to.

zxanner has three layers: device backends that talk to scanners (eSCL first), a local HTTP service
that runs scan jobs and a non-destructive image pipeline, and a web UI that only calls the service's
API. Every limit, option and default comes from the capabilities the device declares at runtime.

- [Design](docs/DESIGN.md)
- [Decisions](docs/DECISIONS.md)
- [Probing a scanner](docs/PROBING.md)
- [Release notes](release-notes/)

**Status:** 0.1.0 scans from the command line. Processing and presets (0.2.0), the service (0.3.0) and the
web UI (0.4.0) follow; see [Decisions](docs/DECISIONS.md), D-012. No real scanner has been verified yet.

## Use

```sh
uv run zx devices                                # scanners on the network
uv run zx caps 192.168.1.20                      # everything one declares
uv run zx scan 192.168.1.20 --source feeder --resolution 300 --out ~/Scans
```

What is left out of `zx scan` is chosen from what the scanner declares. A request it does not support
is refused with the nearest supported values. With no scanner at hand, run a fake one:
`uv run fake-scanner synthetic/flatbed-adf`, then `uv run zx scan localhost:9095`.

## Development

Needs [uv](https://docs.astral.sh/uv/); it fetches Python 3.12 itself.

```sh
make setup   # install the workspace and the git hooks
make check   # lint, types and tests: what CI runs
make fmt     # fix formatting
```

| Package | What it is |
|---|---|
| `packages/zxanner-device` | The backend interface, capability model, validation, quirks |
| `packages/zxanner-escl` | The eSCL backend |
| `packages/zxanner-core` | Image pipeline, storage, presets |
| `packages/zxanner-service` | The HTTP service |
| `packages/zxanner-cli` | The `zx` command |

Work goes through issue branches (`<issue>-<kind>-<slug>`) and pull requests into the open release
branch, `dev-<version>`. `main` moves only by fast-forward to a finished release branch.
