# SPDX-License-Identifier: GPL-3.0-or-later
"""Where CtrlPad.exe starts."""
import traceback

from ctrlpad.__main__ import main

try:
    main()
except Exception:
    traceback.print_exc()  # Windows only shows it in a window, and we want it in the log
    raise
