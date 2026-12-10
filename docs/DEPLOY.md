# Running the service

zxanner is meant to run on a machine that is always on, on the same network as the scanner (D-009). There
are two ways; both serve the API at `http://127.0.0.1:8420/api` (its documentation is at `/api/docs`).

**There is no password** (D-006). The service listens on its own machine only until you tell it otherwise.
Open it to a network you trust, never to the internet.

## With Docker, on Linux

The image is private, so log in to the registry once with a token that can read packages:

```sh
docker login ghcr.io
docker compose -f deploy/compose.yaml up -d
```

| Variable | Default | |
|---|---|---|
| `ZXANNER_HOST` | `127.0.0.1` | `0.0.0.0` opens it to the network |
| `ZXANNER_PORT` | `8420` | |
| `ZXANNER_VERSION` | `latest` | |
| `ZXANNER_DATA_DIR` | a volume | A directory of yours instead; it must belong to user 10001 |

It uses the host's network, because scanners announce themselves by multicast. Docker on a Mac cannot do
that: there, run it with `-p 127.0.0.1:8420:8420` and connect to the scanner by its address.

To upgrade: `docker compose -f deploy/compose.yaml pull`, then `up -d` again.

## Without a container, with systemd

```sh
gh release download v<version> --repo wkusnierczyk/zxanner --dir wheels --clobber
deploy/install.sh wheels
```

installs `zx` with [uv](https://docs.astral.sh/uv/), and a systemd unit of your own user. Run it again with a
newer release to upgrade. `journalctl --user -u zxanner` shows its log, with the end of every scan and what the scanner said if it failed. Install Tesseract with its language
data for searchable output.

## USB and older scanners

Scanners that speak no eSCL are reached through SANE, by a backend of its own that is not installed by itself:

```sh
sudo apt install sane-utils
deploy/install.sh wheels sane
zx devices
```

Later upgrades keep it. Do not install zxanner by its name with `uv` or `pip`: it is not on PyPI, and a package
of that name there would not be ours. If `scanimage -L` finds a scanner, so does zxanner. The container image does not include it.

## Configuration

`config.yaml` in the data directory (`/data` in the container, else `~/.local/share/zxanner`), read when the
service starts:

```yaml
host: 0.0.0.0                  # the network; 127.0.0.1 if left out
port: 8420
allowed_hosts: [scans.example.org]   # names it is reached by, beside addresses, bare and .local names
devices: [192.168.1.20]        # scanners to connect to even if they do not announce themselves
destinations:
  archive: /srv/scans          # in a container, a path inside it: mount it as well
```

## The data directory

Back up all of it but `derived/`, which is a cache. `zxanner.sqlite` can be built again from the files with
`zx maintenance reindex`, apart from the jobs' events. Masters are never deleted by themselves:
`zx maintenance delete-unused` lists those that no document holds, and deletes them with `--yes`.

## From another machine

```sh
export ZXANNER_API=http://workstation:8420
zx scan office --preset contract --export ~/Documents
```
