# Device data

Everything zxanner knows about particular devices. No code here, and no device knowledge in the code.

- `quirks/<vendor>/<model>.yaml`: deviations from protocol-standard behaviour, each with evidence.
- `profiles/<vendor>/<model>.yaml`: what the probe tool found, as a reviewed summary.

## A quirk file

```yaml
version: 1
match:
  make: Acme
  model: "Scan 1*"        # `*` and `?` match as in file names; case does not matter
  firmware: ">=2.0,<3"    # optional; comparisons joined by commas
quirks:
  - id: busy-grace
    effect: { retry_busy_after_ms: 1500, max_retries: 5 }
    evidence: fixtures/acme/scan-1/busy-after-job.json
```

The effects are a closed list; a file naming any other does not load.

| Effect | Meaning |
|---|---|
| `always_delete_job_after_last_page` | The device keeps a finished job until it is deleted. |
| `{ retry_busy_after_ms, max_retries }` | It reports busy for a while after a job: wait and try again. |
| `{ retry_wake_after_ms, max_retries }` | It needs this long to wake up. |
| `{ omit_settings: [names] }` | It declares these adjustments or extras (named as in its capabilities) but rejects or ignores them. They are no longer offered. |
| `{ drop_resolutions: [dpi], source }` | It declares these resolutions but does not deliver them. They are no longer offered. `source` is optional. |

`evidence` is a path from the repository's root to the recording that shows the behaviour. CI fails on
a quirk whose evidence does not exist (`make structure`).
