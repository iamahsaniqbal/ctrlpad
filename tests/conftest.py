# SPDX-License-Identifier: GPL-3.0-or-later
import sys

# These need evdev and D-Bus. What replaces them on Windows is tested in test_winput.py and test_windows.py.
collect_ignore = ["test_agent.py", "test_helper.py"] if sys.platform == "win32" else []
