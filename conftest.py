"""For every test: what is installed on this machine, and which scanners it knows, must not matter."""

import os

# The SANE backend then says that there is no `scanimage`. Its own tests say which one they mean.
os.environ["ZXANNER_SCANIMAGE"] = "/no/scanimage/in/tests"
