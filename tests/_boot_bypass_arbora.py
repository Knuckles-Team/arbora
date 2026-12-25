"""Arbora as it is served, with the switch of ``arbora-identity bypass`` in a test folder.

Only root of the host can write the real folder, and a test is not root. So the folder and
its owner are the test's. Every other check of the file is the one that is served.
"""

from __future__ import annotations

import os
from pathlib import Path

from arbora.access import bypass

if __name__ == "__main__":
    bypass.BYPASS_FOLDER = Path(os.environ["BOOT_BYPASS_FOLDER"])
    assert bypass.read_bypass.__kwdefaults__ is not None
    bypass.read_bypass.__kwdefaults__["owner"] = os.getuid()
    from arbora.console import main

    main()
