#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds dist/padlayer_<version>_all.deb. Needs only dpkg-deb, no root.
set -eu
umask 022
cd "$(dirname "$0")"
version=$(sed -n 's/__version__ = "\(.*\)"/\1/p' padlayer/__init__.py)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

install -Dm644 -t "$root/usr/lib/python3/dist-packages/padlayer" padlayer/*.py
install -Dm644 -t "$root/usr/lib/systemd/system" packaging/padlayer-input.service
install -Dm644 -t "$root/usr/share/applications" packaging/padlayer.desktop
install -Dm644 packaging/padlayer-agent.desktop "$root/etc/xdg/autostart/padlayer.desktop"
install -Dm644 -t "$root/usr/share/icons/hicolor/scalable/apps" packaging/padlayer.svg
install -Dm644 -t "$root/usr/share/doc/padlayer" README.md packaging/copyright
mkdir -p "$root/usr/bin" "$root/DEBIAN"
printf '#!/usr/bin/python3 -I\nfrom padlayer.__main__ import main\n\nmain()\n' > "$root/usr/bin/padlayer"
chmod 755 "$root/usr/bin/padlayer"
install -m755 -t "$root/DEBIAN" packaging/postinst packaging/prerm packaging/postrm
echo /etc/xdg/autostart/padlayer.desktop > "$root/DEBIAN/conffiles"
cat > "$root/DEBIAN/control" <<EOF
Package: padlayer
Version: $version
Section: utils
Priority: optional
Architecture: all
Maintainer: PadLayer contributors <iamahsaniqbal@users.noreply.github.com>
Homepage: https://github.com/iamahsaniqbal/padlayer
Installed-Size: $(du -sk "$root/usr" | cut -f1)
Depends: python3 (>= 3.11), python3-evdev, python3-pyqt6, wireplumber, libsystemd0, systemd
Recommends: xwayland
Description: Hold a key to turn the touchpad into a control pad
 While the key is held, the edges of the touchpad control volume, brightness
 and media, the top row holds your own buttons, and shapes drawn in the middle
 run actions. Let go and it is a normal touchpad again.
EOF
mkdir -p dist
dpkg-deb --root-owner-group --build "$root" "dist/padlayer_${version}_all.deb"
