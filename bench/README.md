# Measurements

What zxanner claims about quality is measured here and recorded in `results/`.

```sh
make bench
```

draws a labelled reference set (`reference.py`: 24 pages at known angles, 48 pages blank and not, 9 pages
of text in Polish, German and English, 72 pages lying all four ways), runs the pipeline over it and writes
`results/synthetic/reference/`. The same seed gives the same pages. CI fails when a figure misses its bound
in `measure.py`.

| Figure | File | Result | Bound |
|---|---|---|---|
| Deskew, median residual angle | `geometry.csv` | under 0.01° | 0.05° |
| Deskew, largest residual angle | `geometry.csv` | 0.01° | 0.15° |
| Pages turned the wrong way | `orientation.csv` | none of 72 | none |
| Pages the right way up afterwards | `orientation.csv` | 0.88 | 0.85 |
| Blank pages, precision | `blank.csv` | 1.00 (24 of 24) | 0.95 |
| Blank pages, recall | `blank.csv` | 1.00 (24 of 24) | 0.95 |
| Colour difference (mean CIEDE2000) without a profile | `color.csv` | 5.18 | |
| The same with one, on the patches it was made from | `color.csv` | 0.44 | 1.0 |
| The same on patches left out of it | `color.csv` | 0.47 | 1.5 |
| Noise of eight averaged passes, against 1/√8 | `multipass.csv` | 0.87 | 1.05 |
| Descreened print, against the best plain blur | `descreen.csv` | 0.97 at worst | 1.0 |
| OCR character accuracy, en / de / pl | `ocr.csv` | 1.00 / 1.00 / 1.00 | 0.97 |

The first run had a blank-page precision of 0.86: pages with nothing but a page number were taken for blank,
since a digit has no more ink than some dust. Marks are told from dust by size since then.

Orientation is counted twice, because turning an upright page over does harm and leaving a sideways one does
not. Below 150 dpi Tesseract was wrong in most of its answers, with a confidence of up to 10.7, so there the
page is left as it lies. What is missed at 150 dpi is 8-point text.

The scanner whose colours are corrected is made up: it mixes its channels, bends its tones and adds noise, but it
is smooth and the same everywhere on the glass, which a real one is not. Expect a real device to come out worse.
`zx profile make` reports the same three figures for yours and keeps them under `devices/<id>/measurements/`.

Averaging does a little better than the square root of the number of passes allows, because laying a pass over by a
part of a pixel smooths it slightly; the fine lines of the sample keep their contrast to 2 %. The blur that
descreening is compared with is the best of eight widths for each screen, picked knowing the answer.

**What these figures are worth.** The pages are drawn, not scanned: their flaws are the ones someone thought
of, and their fonts are clean. They show that a change made something worse; they do not say how well a real
scanner's pages come out. That takes real labelled scans:

```sh
uv run python -m bench.measure --labelled ~/scans --out bench/results/<vendor>/<model>
```

with a `labels.csv` beside the scans. `file` and `dpi` are required; `angle` (clockwise, in degrees), `turned` (0, 90, 180 or 270), `blank`
(`true` or `false`), and `language` with `text` (a file) each add the page to that measurement.

`results/<vendor>/<model>/` also holds what the probe tool measures on a device.

The fonts are DejaVu, under the licence beside them.
