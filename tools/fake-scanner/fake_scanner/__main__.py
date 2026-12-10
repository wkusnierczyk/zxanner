"""Runs a fake scanner until interrupted."""

from __future__ import annotations

import argparse
import socket
import threading
from collections.abc import Sequence

from zeroconf import ServiceInfo, Zeroconf

from fake_scanner.fixtures import load_fixture
from fake_scanner.paper import photo_sheet
from fake_scanner.server import FakeScanner, Faults


def main(arguments: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fake-scanner", description=__doc__)
    parser.add_argument("fixture", help="a directory, or a name such as synthetic/flatbed-adf")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9095)
    parser.add_argument("--sheets", type=int, default=3, help="sheets in the feeder")
    parser.add_argument(
        "--reload", action="store_true", help="fill the feeder again after each job"
    )
    parser.add_argument("--photos", action="store_true", help="three photos on the glass")
    parser.add_argument("--busy", type=int, default=0, help="answer this many jobs with busy")
    parser.add_argument("--jam-after", type=int, help="jam after this many pages")
    parser.add_argument("--page-delay", type=float, default=0, help="seconds before each page")
    parser.add_argument("--advertise", action="store_true", help="announce it over mDNS")
    options = parser.parse_args(arguments)

    faults = Faults(busy=options.busy, jam_after=options.jam_after, page_delay=options.page_delay)
    scanner = FakeScanner(
        load_fixture(options.fixture),
        sheets=options.sheets,
        platen=photo_sheet() if options.photos else None,
        faults=faults,
        host=options.host,
        port=options.port,
        auto_reload=options.reload,
    )
    with scanner:
        print(f"{scanner.fixture.name} at {scanner.address}", flush=True)
        zeroconf = _advertise(scanner, options.host) if options.advertise else None
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            if zeroconf:
                zeroconf.close()


def _advertise(scanner: FakeScanner, host: str) -> Zeroconf:
    zeroconf = Zeroconf()
    kind = "_uscan._tcp.local."
    name = scanner.fixture.path.name
    zeroconf.register_service(
        ServiceInfo(
            kind,
            f"Fake {name}.{kind}",
            addresses=[socket.inet_aton(host)],
            port=scanner.port,
            properties={"rs": "eSCL", "ty": f"Fake {name}", "txtvers": "1"},
            server=f"fake-{name}.local.",
        )
    )
    return zeroconf


if __name__ == "__main__":
    main()
