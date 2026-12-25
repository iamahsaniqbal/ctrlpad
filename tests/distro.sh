#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs CtrlPad on a Linux distribution the way the README says, and uses it with a virtual keyboard and touchpad.
# Run by .github/workflows/distros.yml. Not for your own computer: your desktop would see the virtual devices.
#
#   tests/distro.sh fedora:latest [x11|xfce|gnome|kde|sway]
set -eu
image=$1 desktop=${2:-x11}
[ "${CI-}" ] || { echo "only for throwaway test machines" >&2; exit 1; }
cd "$(dirname "$0")/.."

# deps: what the README tells people to install. tools: only for this test, plus what every real system has.
case $image in
    fedora*) add="dnf install -y" deps="python3-evdev python3-pyqt6 wireplumber adwaita-icon-theme"
        tools="systemd systemd-udev systemd-pam python3-pytest xorg-x11-server-Xvfb xwininfo dbus-daemon procps-ng
               pipewire" ;;
    archlinux*) add="pacman -Syu --noconfirm --needed"
        deps="python-evdev python-pyqt6 qt6-svg wireplumber adwaita-icon-theme"
        tools="python-pytest xorg-server-xvfb xorg-xwininfo procps-ng pipewire ttf-dejavu" ;;
    opensuse*) add="zypper -n install" deps="python3-evdev python3-PyQt6 wireplumber adwaita-icon-theme"
        tools="systemd udev python3-pytest xorg-x11-server-Xvfb xwininfo dbus-1-daemon procps pipewire dejavu-fonts" ;;
    *) add="apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y" deps=""
        tools="systemd-sysv udev libpam-systemd dbus python3-pytest xvfb x11-utils procps pipewire" ;;
esac
case $desktop in
    gnome) tools="$tools mutter xorg-x11-server-Xwayland" ;;
    kde) tools="$tools kwin-wayland xorg-x11-server-Xwayland" ;;
    sway) tools="$tools sway xorg-x11-server-Xwayland" ;;
    xfce) tools="$tools xfwm4" ;;
esac

docker build -t test-machine - > build.log 2>&1 <<EOF || { tail -40 build.log; exit 1; }
FROM $image
RUN $add $deps $(echo $tools)
RUN useradd -m tester
EOF
init=$(docker run --rm test-machine sh -c 'command -v init || echo /usr/lib/systemd/systemd')
docker run -d --name machine --privileged --cgroupns=private --tmpfs /run --tmpfs /tmp -e container=docker \
    -v /dev/input:/dev/input -v "$PWD:/src:ro" test-machine "$init"
trap 'docker cp -q machine:/root/pictures . || true; docker rm -f machine > /dev/null' EXIT

docker exec -i machine sh -eu <<EOF
. /etc/os-release
echo "== \$PRETTY_NAME, \$(/usr/bin/python3 -V), \$(systemctl --version | head -1), $desktop"
for _ in \$(seq 30); do
    systemctl is-system-running 2> /dev/null | grep -qE 'running|degraded' && break
    sleep 1
done
cp -r /src /root/ctrlpad
cd /root/ctrlpad
if command -v apt-get > /dev/null; then
    ./build-deb.sh
    DEBIAN_FRONTEND=noninteractive apt-get install -y ./dist/*.deb > /tmp/apt.log || { tail -20 /tmp/apt.log; exit 1; }
    remove="apt-get purge -y ctrlpad"
    if ./install.sh --remove; then echo "FAILED: install.sh touched the package"; exit 1; fi
else
    ./install.sh
    remove="./install.sh --remove"
fi
/usr/bin/python3 -m pytest -q -p no:cacheprovider
ctrlpad --version
sleep 3
systemctl is-active ctrlpad-input || { journalctl -u ctrlpad-input --no-pager | tail -30; exit 1; }
PYTHONPATH=. /usr/bin/python3 tests/real_devices.py $desktop
mkdir /root/pictures
cp /tmp/map.png /tmp/settings.png /root/pictures
systemctl show ctrlpad-input -p NRestarts --value | grep -x 0
systemctl stop ctrlpad-test
\$remove > /dev/null
for left in /usr/bin/ctrlpad /usr/local/bin/ctrlpad /usr/local/lib/ctrlpad /etc/xdg/autostart/ctrlpad.desktop; do
    if [ -e \$left ]; then echo "FAILED: \$left is still there after removing"; exit 1; fi
done
if systemctl is-active ctrlpad-input; then echo "FAILED: still running after removing"; exit 1; fi
echo "== PASSED: \$PRETTY_NAME, $desktop"
EOF
