"""Put every project's source folder on the import path when testing from the root.

Each project (contracts/, sim/, runtime/, modules/*) installs on its own; this
lets `pytest` in the repository root run all of them from source with no
install. A new module is picked up without editing any configuration.
"""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
_paths = [ROOT / "contracts" / "src", ROOT / "sim" / "src", ROOT / "runtime" / "src",
          ROOT / "service" / "src",
          *sorted((ROOT / "modules").glob("*/src")), *sorted((ROOT / "adapters").glob("*/src")),
          ROOT / "modules" / "control"]
for p in reversed(_paths):
    if p.exists() and str(p) not in sys.path:
        sys.path.insert(0, str(p))
