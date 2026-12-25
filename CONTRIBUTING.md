# Contributing

Thanks for helping. The most useful thing right now is **trying PadLayer on your laptop** and telling us how it went,
especially on GNOME, Fedora, Arch, or with an unusual touchpad.

## Set up

```bash
sudo apt install python3-evdev python3-pyqt6 python3-pytest
python3 -m pytest
```

The tests use a fake keyboard and touchpad, so they never touch your real ones.

To try a change for real, build and install the package:

```bash
./build-deb.sh
sudo apt install --reinstall ./dist/padlayer_*_all.deb
pkill -f "padlayer agent"; padlayer
```

## Good to know

- `helper.py` can see the keyboard. Keep it small, and read [SECURITY.md](SECURITY.md) before changing it.
- `pad.py` has no Qt and no devices in it, so gestures stay easy to test.
- A bug fix comes with a test that fails without it.
- No new dependencies without talking about it first.

By contributing you agree that your work is released under GPL-3.0-or-later.

## Wanted

- Packages for Fedora and Arch
- *Show desktop* and *Window overview* on GNOME
- Reordering the top buttons
- Support for more than one touchpad
