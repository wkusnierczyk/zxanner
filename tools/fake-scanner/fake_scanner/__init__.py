"""A scanner that is not there: serves a fixture set over its protocol, and fails on demand.

It shares no code with the backends, so a mistake in one does not hide in the other.
"""

from fake_scanner.fixtures import Fixture, Recording, find_fixtures, fixtures_root, load_fixture
from fake_scanner.paper import Sheet, blank_sheet, photo_sheet, text_sheet
from fake_scanner.server import FakeScanner, Faults

__all__ = [
    "FakeScanner",
    "Faults",
    "Fixture",
    "Recording",
    "Sheet",
    "blank_sheet",
    "find_fixtures",
    "fixtures_root",
    "load_fixture",
    "photo_sheet",
    "text_sheet",
]
