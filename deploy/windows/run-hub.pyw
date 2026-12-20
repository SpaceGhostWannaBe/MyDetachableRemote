"""Keeps the TV Commander hub running, without a console window.

Started at sign-in by the "TV Commander hub" scheduled task (pythonw.exe run-hub.pyw).
Runs ``python -m tvcommander --hub`` from this folder and starts it again when it exits. The hub's settings, pairings and log are in
the ``data`` folder next to this one (TVCOMMANDER_HOME).
"""

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent             # ...\TVCommander\app
DATA = HERE.parent / "data"                         # ...\TVCommander\data
PYTHON = Path(sys.executable).with_name("python.exe")  # pythonw.exe's console twin, run hidden
NO_WINDOW = 0x08000000

env = dict(os.environ, TVCOMMANDER_HOME=str(DATA))
while True:
    started = time.time()
    subprocess.run([str(PYTHON), "-m", "tvcommander", "--hub"], cwd=HERE, env=env, creationflags=NO_WINDOW,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Back off if it keeps failing right away (for example the port is taken).
    time.sleep(3 if time.time() - started > 60 else 30)
