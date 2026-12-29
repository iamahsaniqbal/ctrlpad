#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs CtrlPad on Linux with systemd: Fedora, Arch, openSUSE and others. For Ubuntu and Debian there is a .deb.
#
#   sudo ./install.sh              download the program, check it, and install or update
#   sudo ./install.sh <program>    install one that you built yourself, see CONTRIBUTING.md
#   sudo ./install.sh --remove     remove it (your settings stay)
set -eu
umask 022
case ${1-} in "" | --remove) program= ;; *) program=$(realpath -- "$1") ;; esac
cd "$(dirname "$0")"

fail() {
    echo "ctrlpad: $*" >&2
    exit 1
}

# Versions before 0.5 were written in Python.
remove_python_version() {
    lib=/usr/local/lib/ctrlpad
    [ -d $lib ] || return 0
    rm -f $lib/ctrlpad/*.py $lib/ctrlpad/__pycache__/*.pyc
    rmdir $lib/ctrlpad/__pycache__ $lib/ctrlpad $lib || true
}

[ "$(id -u)" = 0 ] || fail "run this with sudo"
[ -d /run/systemd/system ] || fail "this needs systemd"
[ ! -e /usr/bin/ctrlpad ] || fail "it's installed as a package, update or remove that instead"
[ $# -le 1 ] || fail "usage: sudo ./install.sh [<program> | --remove]"

if [ "${1-}" = --remove ]; then
    systemctl disable --now ctrlpad-input.service || true
    rm -f /usr/local/bin/ctrlpad /etc/systemd/system/ctrlpad-input.service /etc/xdg/autostart/ctrlpad.desktop \
        /usr/local/share/applications/ctrlpad.desktop /usr/local/share/icons/hicolor/scalable/apps/ctrlpad.svg
    remove_python_version
    systemctl daemon-reload
    echo "CtrlPad is removed. To stop it right now: pkill -f 'ctrlpad agent'"
    exit
fi

command -v wpctl > /dev/null || fail "this needs wpctl, from the wireplumber package"
if [ -z "$program" ]; then
    version=$(sed -n 's/^version = "\(.*\)"/\1/p' rust/Cargo.toml | head -n 1)
    name=ctrlpad-$version-linux-$(uname -m)
    # Not from the release page: whoever could change the program there could change this too.
    sum=$(sed -n "s/  $name\$//p" packaging/linux.sha256)
    [ -n "$sum" ] || fail "there's no $name to download. Build it yourself, see CONTRIBUTING.md"
    folder=$(mktemp -d)
    trap 'rm -rf "$folder"' EXIT
    program=$folder/ctrlpad
    curl --proto '=https' --location --fail --progress-bar --output "$program" \
        "https://github.com/iamahsaniqbal/ctrlpad/releases/download/v$version/$name" || fail "the download didn't work"
    echo "$sum  $program" | sha256sum --check --status || fail "that isn't the program it should be, so nothing was installed"
    chmod 755 "$program"
fi
"$program" --version || fail "this program doesn't run on this computer"

install -Dm755 "$program" /usr/local/bin/ctrlpad
install -Dm644 -t /usr/local/share/applications packaging/ctrlpad.desktop
install -Dm644 -t /usr/local/share/icons/hicolor/scalable/apps packaging/ctrlpad.svg
install -Dm644 packaging/ctrlpad-agent.desktop /etc/xdg/autostart/ctrlpad.desktop
sed 's|/usr/bin/|/usr/local/bin/|' packaging/ctrlpad-input.service > /etc/systemd/system/ctrlpad-input.service
remove_python_version
systemctl daemon-reload
systemctl enable ctrlpad-input.service
systemctl restart ctrlpad-input.service
echo "CtrlPad is installed. Open it once from your app menu."
