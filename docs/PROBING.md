# Probing a scanner

`zx-probe` asks a scanner for everything it declares, tries every combination, and writes down what it
really does: fixtures to test against, a profile, measurements, and candidate quirks. It needs no
knowledge of the model.

```sh
uv run zx devices                                                # find its address
uv run zx-probe 192.168.1.20 --as vendor/model --dry-run         # what it would try
uv run zx-probe 192.168.1.20 --as vendor/model --strip           # a quick first pass
uv run zx-probe 192.168.1.20 --as vendor/model --interactive --patch 80,120,30,30
```

The last is the full run. Put a sheet with a uniform area on the glass for `--patch` (x, y, width,
height in mm), and a stack of paper in the feeder: each feeder configuration takes one sheet and then cancels
the job. Some devices have drawn in the next sheet by then and pass it through. `--sheets 0` lets every
configuration take the whole stack instead.
`--interactive` asks for more when it runs out, and for the faults that need a hand (an empty feeder,
an open cover). A full run takes a while; `--only source=feeder` and the like do a part of it, but
each run writes the summary files anew.

## What it writes

| Where | What |
|---|---|
| `fixtures/<vendor>/<model>/` | The device's answers, every job's shape and exchanges, the faults |
| `devices/profiles/<vendor>/<model>.yaml` | A summary of what it offers |
| `devices/quirks/<vendor>/<model>.candidate` | Deviations that look like quirks, if any |
| `bench/results/<vendor>/<model>/phase0.csv` | One row per page: size, resolution, time, noise |

Serial numbers, UUIDs, network addresses and host names are replaced where they can be told by their shape; a name
such as `office` cannot, outside an address. What SANE lists (`list.txt`) has every scanner it found. The pages themselves are never
written, unless `--keep DIR` asks for them; keep that directory out of the repository.

## Before committing

1. Read through `fixtures/<vendor>/<model>/` for anything that still names the unit or the network.
2. Look at each candidate quirk and its evidence. Rename the file to `.yaml` to put it in force, or
   delete what is no quirk. `make structure` checks it.
3. Run `make test`: the conformance suite picks the new set up by itself.
4. Record what it answers in `docs/DECISIONS.md`.

## Reliability

```sh
uv run zx-probe 192.168.1.20 --as vendor/model --soak 50 --interactive --only resolution=300
```

repeats a scan from the feeder and writes `reliability.csv`. Each run takes whatever is in the feeder and sees the
job end by itself, so put in a sheet or two at a time; it asks for more. `--sheets 1` takes one sheet a run
from a full stack instead, and cancels each job after it. It fails if any run did.
