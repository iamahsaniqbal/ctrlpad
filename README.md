# PadLayer

**Keyboards have layers. Now your touchpad has one.**

Hold a key and your touchpad becomes a control pad: volume, brightness, media, your own buttons, and shapes you draw.
Let go and it's a normal touchpad again.

![PadLayer in use](docs/demo.gif)

[Watch the full guide (video)](docs/padlayer-guide.mp4)

| Where | What it does (you can change all of it) |
|---|---|
| Right edge | Slide for volume |
| Left edge | Slide for brightness |
| Bottom edge | Tap to skip 10 seconds, slide to skip further |
| Top row | Up to 6 buttons: screenshot, play/pause, mute, any command |
| Middle | Draw a shape to run an action |

A map shows on screen while you hold the key, so you can see what's under your finger.

## Install

**Ubuntu, Debian and relatives:** download the `.deb` from [Releases](https://github.com/iamahsaniqbal/padlayer/releases), then:

```bash
sudo apt install ./padlayer_*_all.deb
```

Open **PadLayer** from the app menu once. After that it starts by itself when you log in.

To remove it: `sudo apt purge padlayer`

## Use it

1. Hold **Right Ctrl** until the map appears.
2. Touch the pad. If a finger is already on it, lift it first.
3. Let go of the key when you're done.

Open **PadLayer** to pick another key, change what the edges do, add buttons, or record your own shapes.

<img src="docs/settings.png" alt="PadLayer settings window" width="420">

## Does it work on my laptop?

| | |
|---|---|
| Tested | Ubuntu 26.04, KDE Plasma 6.6 on Wayland, Elan touchpad |
| Should work, not tested yet | GNOME and other desktops, X11, other touchpads |
| Needed | systemd, PipeWire, Python 3.11 or newer; X11 or XWayland for the map |
| KDE Plasma only | The *Show desktop* and *Window overview* actions |

One touchpad at a time: the first one found. [Tell us how it went](https://github.com/iamahsaniqbal/padlayer/issues) on yours.

## Is it safe?

To notice the hold key, something has to watch the keyboard. That is one small service, `padlayer-input`
([`helper.py`](padlayer/helper.py)), kept apart from everything else:

- It isn't root and can't become root: it runs as a throwaway user with no privileges.
- It can only read input devices, so it can't fake typing or clicks. It has no network access and can't open your files.
- It can only be asked to watch Ctrl, Alt or Menu. No other key is ever passed on, stored or logged.
- Only the person at the screen can connect to it.
- If it stops for any reason, the kernel gives the touchpad straight back.

Your own commands run as you, never as root. Known limits, and how to report a problem: [SECURITY.md](SECURITY.md).

## Something wrong?

```bash
journalctl -u padlayer-input     # the input service
pkill -f "padlayer agent"; padlayer agent     # the app, with its messages in the terminal
```

Settings are in `~/.config/padlayer/config.json`.

## How it's built

| File | Job |
|---|---|
| `helper.py` | Input service: keyboard and touchpad in, finger positions out |
| `pad.py` | What a touch means, and shape matching |
| `agent.py` | Background app: shows the map, runs the actions |
| `system.py` | Volume, brightness, media, desktop actions |
| `settings.py`, `mapview.py`, `config.py` | Settings window, map drawing, settings file |

Want to help? See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence and credits

[GPL-3.0-or-later](LICENSE). Inspired by ZincWolf Trackpad for macOS; not connected to it.
Shapes are matched with the [$P point-cloud recogniser](https://depts.washington.edu/acelab/proj/dollar/pdollar.html).
