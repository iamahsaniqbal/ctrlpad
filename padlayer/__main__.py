# SPDX-License-Identifier: GPL-3.0-or-later
import sys

from . import __version__

USAGE = """usage: padlayer [settings | agent | input | --version]

  settings  open the settings window (default)
  agent     run in the background (starts by itself when you log in)
  input     the input service (started by systemd)"""


def main():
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
