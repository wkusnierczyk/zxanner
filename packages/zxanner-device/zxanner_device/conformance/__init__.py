"""What a backend and a device must do to count as supported.

Each check takes a `Harness`, which a backend's tests provide: a device to talk to, usually a fake one
replaying a fixture set, and a way to make it misbehave. A check raises `AssertionError` when the
backend falls short, and runs within a time limit, so a hung job is a failure too. Nothing here needs
a test framework; a backend's tests run every applicable check, one test each.
"""

from zxanner_device.conformance.checks import CHECKS, Check, applicable, run
from zxanner_device.conformance.harness import FAULTS, Harness

__all__ = ["CHECKS", "FAULTS", "Check", "Harness", "applicable", "run"]
