# zxanner-sane

Scanners that speak no eSCL: USB devices and older ones, through [SANE](http://www.sane-project.org).

It runs SANE's own `scanimage` (package `sane-utils` or `sane-backends`; 1.0.29 or newer, for
`--batch-print`) rather than binding to the library: no native dependency, a driver that crashes takes
nothing with it, and what it says can be recorded and replayed.

- Installed beside the others, it is found by itself. With uv: `uv tool install zxanner-cli --with zxanner-sane`.
- Network scanners that SANE reaches through `sane-airscan` are left out when looking for devices, since the
  eSCL backend reaches them directly. They can still be named: `zx caps "airscan:e0:Some Scanner"`.
- SANE tells nothing of a feeder before a scan is tried, so a device's status has no feeder state.
- `$ZXANNER_SCANIMAGE` names another `scanimage`.
