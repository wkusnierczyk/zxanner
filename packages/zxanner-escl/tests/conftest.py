"""Puts this directory on the path, for the samples the tests share."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
