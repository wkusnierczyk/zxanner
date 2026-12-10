# Fixtures

Devices to test against without having them. `<vendor>/<model>/` holds what the probe tool recorded
from a real device; `synthetic/<name>/` holds devices made up to cover a shape. Nothing synthetic is
evidence of how a real device behaves.

```
<vendor>/<model>/
  meta.yaml            what this set is
  capabilities.xml     the device's answer, identifiers scrubbed
  status.xml           the same, when recorded
  jobs/<name>.json     recorded jobs, optional
  faults/<name>.json   recorded faults, optional: the evidence quirks point to
```

A SANE set holds what `scanimage` prints instead of XML: `list.txt` for the devices, separated by tabs, and
`options.txt` with one `options-<source>.txt` for each source, as `scanimage --source=… -A` shows them.

`meta.yaml`:

```yaml
protocol: escl             # which fake speaks for it
provenance: recorded       # or synthetic
faults: [busy, jam]        # the fault scenarios the conformance suite runs on it
warnings: []               # delivery warnings the device is known to cause
```

A recorded job keeps what was asked and the shape of what came, never the page itself, so no scanned
content is committed and the files stay small. The fake scanner draws a page of that shape.

```json
{
  "settings": { "source": "Platen", "color": "Grayscale8", "format": "image/jpeg", "resolution": [300, 300],
                "duplex": false, "regions": [[0, 0, 2550, 3508]] },
  "pages": [{ "mime": "image/jpeg", "width": 2550, "height": 3508, "channels": 1, "bits": 8, "bytes": 812345, "seconds": 9.1 }],
  "exchanges": []
}
```

`exchanges` lists the HTTP requests and answers in order, with bodies only where they are XML.

## Trying one

```sh
uv run fake-scanner synthetic/flatbed-adf --port 9095 --sheets 5 --jam-after 2
```

`PUT /fake` changes it while it runs: `{"load": 5}`, `{"glass": "photos"}`,
`{"picture": {"png": "<base64>", "dpi": 150}}`, `{"clear_jam": true}`, `{"sleep": 2}`,
`{"faults": {"busy": 1}}`. `GET /fake` describes its state.
