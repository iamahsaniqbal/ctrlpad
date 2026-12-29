# Contributing

Thanks for helping. The most useful thing right now is **trying CtrlPad on your laptop** and telling us how it went,
especially on Windows, GNOME, Fedora, Arch, or with an unusual touchpad.

## Set up

CtrlPad for Linux is written in Rust, in `rust/`. Windows still uses the Python version in `ctrlpad/`, until that is rewritten too. A change to what a touch does, or to the settings, has to go into both.

With [Rust](https://rustup.rs) 1.95 or newer:

```bash
sudo apt install libfontconfig-dev
cd rust
cargo test
```

The tests use a fake keyboard and touchpad, so they never touch your real ones. Many replay answers of the Python version, from `rust/tests/recorded/`. If you change the Python version, record them again with `rust/tests/record.py`.

On KDE, this tries the background app in a nested desktop, away from your own:

```bash
tests/nested.sh python3 rust/tests/desktop.py rust/target/debug/ctrlpad
```

For the Python version: `sudo apt install python3-evdev python3-pyqt6 python3-pytest`, then `python3 -m pytest`.

On GitHub, `tests/distro.sh` also installs CtrlPad on each Linux distribution in `.github/workflows/distros.yml` and uses it there with a virtual keyboard, touchpad and speaker. To add a distribution, add it to both files.

To try a change for real, build it (this needs Docker) and install it:

```bash
./build-linux.sh
./build-deb.sh && sudo apt install --reinstall ./dist/ctrlpad_*_$(dpkg --print-architecture).deb  # Ubuntu, Debian, Linux Mint
sudo ./install.sh dist/ctrlpad  # everything else
pkill -f "ctrlpad agent"; ctrlpad
```

On Windows, with Python 3.13 and [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```powershell
pip install --require-hashes -r packaging\windows\requirements.txt
python -m pytest
python -m ctrlpad                  # try a change
packaging\windows\build.ps1        # build the installer
```

`tests/real_windows.py` presses real keys and clicks, so it only runs on GitHub.

## Where things are

| File in `rust/` | Job |
|---|---|
| `src/input.rs` | Input service: keyboard and touchpad in, finger positions out |
| `src/pad.rs` | What a touch means, and shape matching |
| `src/agent.rs`, `src/map.rs` | Background app: runs the actions, shows the map |
| `src/system.rs`, `src/levels.rs` | Volume, brightness, media, desktop actions |
| `src/settings.rs`, `src/config.rs` | Settings window, settings file |
| `ui/` | What the map and the settings window look like, in [Slint](https://slint.dev) |

| File in `ctrlpad/` (Python) | Job |
|---|---|
| `helper.py` | Linux input service: keyboard and touchpad in, finger positions out |
| `winput.py` | The same for Windows, and holding the mouse back |
| `pad.py` | What a touch means, and shape matching |
| `agent.py` | Background app: shows the map, runs the actions |
| `system.py`, `winsystem.py` | Volume, brightness, media, desktop actions on Linux and on Windows |
| `levels.py` | What those two share |
| `settings.py`, `mapview.py`, `config.py` | Settings window, map drawing, settings file |

`docs/video.py` makes the video, animation and screenshot from the app's own drawing code.

## Good to know

- `input.rs`, `helper.py` and `winput.py` can see the keyboard. Keep them small, and read [SECURITY.md](SECURITY.md) before changing it.
- On Windows, the thread that holds the mouse back must never wait: Windows drops the hook after 0.3 seconds, without saying so. Anything slow goes through `System._later`.
- `pad.rs` and `pad.py` have no windows and no devices in them, so gestures stay easy to test.
- A bug fix comes with a test that fails without it.
- No new dependencies without talking about it first.

## Releasing

`install.sh` only accepts programs whose checksums are in `packaging/linux.sha256`:

1. Set the version in `rust/Cargo.toml` and `ctrlpad/__init__.py`, and push.
2. Copy the two checksums that the *linux* jobs print on GitHub into `packaging/linux.sha256`, and push.
3. Push the tag. The build gives the same program again, and the release stops if it doesn't.

By contributing you agree that your work is released under GPL-3.0-or-later.

## Wanted

- Someone to try the Windows beta on a real touchpad
- Packages for Fedora and Arch
- *Show desktop* and *Window overview* on GNOME
- Reordering the top buttons
- Support for more than one touchpad
