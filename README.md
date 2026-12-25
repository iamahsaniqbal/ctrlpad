# Anamil

*أنامل, Arabic for "fingertips".*

**Hold a key and your touchpad becomes a control pad. Let go and it's a normal touchpad again.**

| Where | What it does (you can change all of it) |
|---|---|
| Right edge | Slide for volume |
| Left edge | Slide for brightness |
| Bottom edge | Tap to skip 10 seconds, slide to skip further |
| Top row | Up to 6 buttons: screenshot, play/pause, mute, any command |
| Middle | Draw a shape to run an action |

A map shows on screen while you hold the key, so you can see what's under your finger.

## Install

```bash
./build-deb.sh
sudo apt install ./dist/anamil_0.2.0_all.deb
```

Open **Anamil** from the app menu once. After that it starts by itself when you log in.

Hold **Right Ctrl**, wait for the map, then touch the pad. If a finger is already on the pad, lift it first.

## Privacy and security

To notice the hold key, something has to watch the keyboard. That is one small service, `anamil-input`
(`anamil/helper.py`), kept apart from everything else:

- It isn't root and can't become root: it runs as a throwaway user with no privileges.
- It can only read input devices, so it can't fake typing or clicks. It has no network access and can't open your files.
- It can only be asked to watch Ctrl, Alt or Menu. No other key is ever passed on, stored or logged.
- Only the person at the screen can connect to it.
- If it stops for any reason, the kernel gives the touchpad straight back.

Your own commands run as you, never as root.

While the screen is locked, buttons and shapes do nothing. Volume, brightness and skipping still work, like media keys.
This relies on the lock screen telling systemd that it's locked. KDE and GNOME do; i3lock and swaylock may not.

## Good to know

- Needs a systemd distro with PipeWire. The map also needs X11 or XWayland.
- *Show desktop* and *Window overview* are KDE Plasma only.
- One touchpad at a time: the first one found.
- Settings are in `~/.config/anamil/config.json`.
- Something wrong? `journalctl -u anamil-input`, or run `anamil agent` in a terminal.

## Develop

```bash
python3 -m pytest
```

| File | Job |
|---|---|
| `helper.py` | Input service: keyboard and touchpad in, finger positions out |
| `pad.py` | What a touch means, and shape matching |
| `agent.py` | Background app: shows the map, runs the actions |
| `system.py` | Volume, brightness, media, desktop actions |
| `settings.py`, `mapview.py`, `config.py` | Settings window, map drawing, settings file |
