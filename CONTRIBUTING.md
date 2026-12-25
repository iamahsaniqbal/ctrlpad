# Contributing

Thanks for helping. The most useful thing right now is **trying CtrlPad on your laptop** and telling us how it went,
especially on GNOME, Fedora, Arch, or with an unusual touchpad.

## Set up

```bash
sudo apt install python3-evdev python3-pyqt6 python3-pytest
python3 -m pytest
```

The tests use a fake keyboard and touchpad, so they never touch your real ones.

On GitHub, `tests/distro.sh` also installs CtrlPad on each Linux distribution in `.github/workflows/distros.yml` and uses it there with a virtual keyboard, touchpad and speaker. To add a distribution, add it to both files.

To try a change for real, build and install the package:

```bash
./build-deb.sh
sudo apt install --reinstall ./dist/ctrlpad_*_all.deb
pkill -f "ctrlpad agent"; ctrlpad
```

## Where things are

| File in `ctrlpad/` | Job |
|---|---|
| `helper.py` | Input service: keyboard and touchpad in, finger positions out |
| `pad.py` | What a touch means, and shape matching |
| `agent.py` | Background app: shows the map, runs the actions |
| `system.py` | Volume, brightness, media, desktop actions |
| `settings.py`, `mapview.py`, `config.py` | Settings window, map drawing, settings file |

`docs/video.py` makes the video, animation and screenshot from the app's own drawing code.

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
