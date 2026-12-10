# Adding a device

A scanner that speaks eSCL, or that SANE knows, works without being added: everything on offer comes from what
it declares. Adding it means recording how it really behaves, so that it stays working and its oddities are
handled. It takes files, not code.

1. **Probe it.** [Probing a scanner](PROBING.md) says how. It leaves a fixture set, a profile, measurements, and
   candidate quirks if the device does not keep its word. For a device reached through SANE, give SANE's name
   for it: `uv run zx-probe "epson2:libusb:001:004" --backend sane --as epson/model`.
2. **Review what was written**, the fixtures for anything that names the unit or your network, and each
   candidate quirk against its evidence. Rename `<model>.candidate` to `<model>.yaml` to put it in force.
   [`devices/README.md`](../devices/README.md) lists what a quirk can do.
3. **Run the checks:** `make check`. The conformance suite finds the new set by itself and takes the recorded
   device through every combination it declares and every fault it showed. *Supported* means that it passes.
4. **Show that nothing else changed:** `tools/checks/zero-diff.sh main HEAD fixtures/ devices/ bench/results/`.

If something else has to change, the neutral model does not fit the device. That is worth more than the device:
say so in an issue, and change the layer rather than making an exception.

## When no quirk fits

The effects a quirk can have are a closed list on purpose. A new one is a change to `zxanner_device/quirks.py`,
to the backends that honour it, and to `docs/DECISIONS.md`.

# Adding a backend

A backend is a package under `packages/` that implements `ScannerBackend` (`zxanner_device/backend.py`) and
announces itself:

```toml
[project.entry-points."zxanner.backends"]
name = "zxanner_name.backend:NameBackend"

[project.entry-points."zxanner.recorders"]   # so that zx-probe can record through it
name = "zxanner_name.recorder:NameRecorder"
```

It needs an `allowed-dependencies.txt`, a fake device for its tests, and a test that runs the conformance suite
over its fixture sets; `packages/zxanner-sane` is the example to follow. Nothing else has to know of it.
