#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs a command in its own D-Bus session and runtime folder, to try CtrlPad in a nested desktop on your own computer:
#
#   tests/nested.sh kwin_wayland --virtual --xwayland --no-lockscreen --exit-with-session 'ctrlpad agent'
#
# In the desktop's own runtime folder, the session's document portal would unmount the real one when it ends,
# and no Flatpak app would start any more.
set -eu
[ $# -gt 0 ] || { echo "usage: $0 <command> [args...]" >&2; exit 2; }
dir=$(mktemp -d /tmp/ctrlpad.XXXXXX) unit=ctrlpad-nested-$$
# Services that the session starts outlive it, so stop them all. -xdev: never delete through a portal's mount.
trap 'systemctl --user stop "$unit.scope" 2>/dev/null || true; find "$dir" -xdev -delete 2>/dev/null || true' EXIT
trap 'exit 143' INT TERM
systemd-run --user --scope --quiet --unit="$unit" -- \
    env -u DISPLAY -u WAYLAND_DISPLAY XDG_RUNTIME_DIR="$dir" dbus-run-session -- "$@"
