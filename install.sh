#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs CtrlPad on Linux with systemd: Fedora, Arch, openSUSE and others. For Ubuntu and Debian there is a .deb.
#
#   sudo ./install.sh             install or update
#   sudo ./install.sh --remove    remove it (your settings stay)
set -eu
umask 022
cd "$(dirname "$0")"
lib=/usr/local/lib/ctrlpad

fail() {
    echo "ctrlpad: $*" >&2
    exit 1
}

[ "$(id -u)" = 0 ] || fail "run this with sudo"
[ -d /run/systemd/system ] || fail "this needs systemd"
[ ! -e /usr/bin/ctrlpad ] || fail "it's installed as a package, update or remove that instead"

if [ "${1-}" = --remove ]; then
    systemctl disable --now ctrlpad-input.service || true
    rm -f /usr/local/bin/ctrlpad /etc/systemd/system/ctrlpad-input.service /etc/xdg/autostart/ctrlpad.desktop \
        /usr/local/share/applications/ctrlpad.desktop /usr/local/share/icons/hicolor/scalable/apps/ctrlpad.svg \
        $lib/ctrlpad/*.py $lib/ctrlpad/__pycache__/*.pyc
    rmdir $lib/ctrlpad/__pycache__ $lib/ctrlpad $lib || true
    systemctl daemon-reload
    echo "CtrlPad is removed. To stop it right now: pkill -f 'ctrlpad agent'"
    exit
fi
[ $# = 0 ] || fail "usage: sudo ./install.sh [--remove]"

/usr/bin/python3 -I -c 'import sys, evdev, PyQt6.QtDBus, PyQt6.QtWidgets; sys.exit(sys.version_info < (3, 11))' ||
    fail "this needs Python 3.11 or newer with evdev and PyQt6, see Install in README.md"
command -v wpctl > /dev/null || fail "this needs wpctl, from the wireplumber package"

install -Dm644 -t $lib/ctrlpad ctrlpad/*.py
/usr/bin/python3 -I -m compileall -q $lib
install -Dm644 -t /usr/local/share/applications packaging/ctrlpad.desktop
install -Dm644 -t /usr/local/share/icons/hicolor/scalable/apps packaging/ctrlpad.svg
install -Dm644 packaging/ctrlpad-agent.desktop /etc/xdg/autostart/ctrlpad.desktop
mkdir -p /usr/local/bin
cat > /usr/local/bin/ctrlpad <<EOF
#!/usr/bin/python3 -I
import sys

sys.path.insert(0, "$lib")
from ctrlpad.__main__ import main

main()
EOF
chmod 755 /usr/local/bin/ctrlpad
sed 's|/usr/bin/|/usr/local/bin/|' packaging/ctrlpad-input.service > /etc/systemd/system/ctrlpad-input.service
systemctl daemon-reload
systemctl enable ctrlpad-input.service
systemctl restart ctrlpad-input.service
echo "CtrlPad is installed. Open it once from your app menu."
