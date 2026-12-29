#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Packs dist/ctrlpad, from build-linux.sh, as dist/ctrlpad_<version>_<architecture>.deb. Needs only dpkg-deb, no root.
set -eu
umask 022
cd "$(dirname "$0")"
version=$(dist/ctrlpad --version | tr - '~')  # 0.5.0~beta1 comes before 0.5.0
architecture=$(dpkg --print-architecture)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

install -Dm755 -t "$root/usr/bin" dist/ctrlpad
install -Dm644 -t "$root/usr/lib/systemd/system" packaging/ctrlpad-input.service
install -Dm644 -t "$root/usr/share/applications" packaging/ctrlpad.desktop
install -Dm644 packaging/ctrlpad-agent.desktop "$root/etc/xdg/autostart/ctrlpad.desktop"
install -Dm644 -t "$root/usr/share/icons/hicolor/scalable/apps" packaging/ctrlpad.svg
install -Dm644 -t "$root/usr/share/doc/ctrlpad" README.md packaging/copyright dist/THIRD-PARTY.txt
gzip -9n "$root/usr/share/doc/ctrlpad/THIRD-PARTY.txt"
mkdir -p "$root/DEBIAN"
install -m755 -t "$root/DEBIAN" packaging/postinst packaging/prerm packaging/postrm
echo /etc/xdg/autostart/ctrlpad.desktop > "$root/DEBIAN/conffiles"
# Everything from libwayland-client0 on is loaded while it runs, so no tool can find it.
cat > "$root/DEBIAN/control" <<EOF
Package: ctrlpad
Version: $version
Section: utils
Priority: optional
Architecture: $architecture
Maintainer: CtrlPad contributors <iamahsaniqbal@users.noreply.github.com>
Homepage: https://github.com/iamahsaniqbal/ctrlpad
Installed-Size: $(du -sk "$root/usr" | cut -f1)
Depends: libc6 (>= 2.36), libgcc-s1, libfontconfig1, fontconfig, systemd, wireplumber, libwayland-client0, libsystemd0, libx11-6, libx11-xcb1, libxcb1, libxcursor1, libxi6, libxkbcommon0, libxkbcommon-x11-0
Recommends: xwayland
Description: Hold a key to turn the touchpad into a control pad
 While the key is held, the edges of the touchpad control volume, brightness
 and media, the top row holds your own buttons, and shapes drawn in the middle
 run actions. Let go and it is a normal touchpad again.
EOF
dpkg-deb --root-owner-group --build "$root" "dist/ctrlpad_${version}_$architecture.deb"
