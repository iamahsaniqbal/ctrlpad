# SPDX-License-Identifier: GPL-3.0-or-later
import faulthandler
import os
import sys
import time
import traceback

from . import __version__

USAGE = """usage: ctrlpad [settings | agent | input | --version]

  settings  open the settings window (default)
  agent     run in the background (starts by itself when you log in)
  input     the input service (started by systemd)"""


def log_to_file():
    """The Windows app has no console, so its messages go where someone reporting a problem can find them."""
    folder = os.path.join(os.environ["LOCALAPPDATA"], "ctrlpad")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "log.txt")
    if os.path.exists(path) and os.path.getsize(path) > 100_000:
        open(path, "w").close()
    sys.stdout = sys.stderr = open(path, "a", buffering=1, encoding="utf-8")
    sys.excepthook = traceback.print_exception  # Qt would otherwise send these to the console
    faulthandler.enable(sys.stderr)
    print(f"\n{time.strftime('%Y-%m-%d %H:%M')} CtrlPad {__version__} {' '.join(sys.argv[1:2])},",
          "Windows {}.{}.{}".format(*sys.getwindowsversion()[:3]))


def main():
    if sys.stderr is None:
        log_to_file()
    command = sys.argv[1] if len(sys.argv) > 1 else "settings"
    if command == "settings":
        from .settings import main as run
    elif command == "agent":
        from .agent import main as run
    elif command == "input":
        from .helper import main as run
    elif command == "--version":
        print(__version__)
        return
    else:
        sys.exit(USAGE)
    run()


if __name__ == "__main__":
    main()
