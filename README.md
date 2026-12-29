<div align="center">

<img src="packaging/ctrlpad.svg" width="112" alt="">

# CtrlPad

**Hold a key. Your touchpad becomes a control pad.**

Volume, brightness, media, your own buttons, and shapes you draw. For Linux, and now Windows (beta).

[![Release](https://img.shields.io/github/v/release/iamahsaniqbal/ctrlpad?label=release&color=3daee9)](https://github.com/iamahsaniqbal/ctrlpad/releases/latest) [![CI](https://github.com/iamahsaniqbal/ctrlpad/actions/workflows/ci.yml/badge.svg)](https://github.com/iamahsaniqbal/ctrlpad/actions/workflows/ci.yml) [![Distros](https://github.com/iamahsaniqbal/ctrlpad/actions/workflows/distros.yml/badge.svg?branch=main)](https://github.com/iamahsaniqbal/ctrlpad/actions/workflows/distros.yml?query=branch%3Amain) [![Licence](https://img.shields.io/github/license/iamahsaniqbal/ctrlpad?label=licence&color=3daee9)](LICENSE)

[**Download for Linux**](https://github.com/iamahsaniqbal/ctrlpad/releases/latest) · [**for Windows**](#windows-beta) · [Watch the 1-minute guide](docs/ctrlpad-guide.mp4) · [Is it safe?](#is-it-safe) · [Contribute](CONTRIBUTING.md)

<img src="docs/demo.gif" width="880" alt="Holding Right Ctrl shows a map on screen. Sliding on the touchpad's edges changes volume and brightness, and drawing a circle opens the window overview.">

</div>

## How it works

Hold **Right Ctrl** and a map appears on screen. Touch the pad, then let go of the key to get your normal touchpad back.

| Part of the touchpad | What it does |
|---|---|
| **Right edge** | Slide for volume |
| **Left edge** | Slide for brightness |
| **Bottom edge** | Tap to skip 10 seconds, slide to go further |
| **Top row** | Up to 6 buttons: screenshot, play/pause, mute, or any command |
| **Middle** | Draw a shape to run an action |

## Install

**Ubuntu, Debian, Linux Mint:** [download the `.deb`](https://github.com/iamahsaniqbal/ctrlpad/releases/latest), then run:

```bash
sudo apt install ~/Downloads/ctrlpad_*_all.deb
```

<details>
<summary><b>Fedora, Arch, openSUSE</b></summary>
<br>

Install what it needs:

```bash
# Fedora
sudo dnf install git python3-evdev python3-pyqt6 wireplumber adwaita-icon-theme
# Arch
sudo pacman -S --needed git python-evdev python-pyqt6 qt6-svg wireplumber adwaita-icon-theme
# openSUSE Tumbleweed
sudo zypper install git python3-evdev python3-PyQt6 wireplumber adwaita-icon-theme
```

Then CtrlPad itself:

```bash
git clone https://github.com/iamahsaniqbal/ctrlpad
cd ctrlpad
sudo ./install.sh
```

To update, run `git pull` and `sudo ./install.sh` again. To remove it, `sudo ./install.sh --remove`.

</details>

Open **CtrlPad** from your app menu once. From then on it starts when you log in.

### Windows (beta)

For Windows 10 (version 1809 or newer) and 11, on laptops with a [Precision Touchpad](https://support.microsoft.com/windows/touch-gestures-for-windows-a9d28305-4818-a5df-4e2b-e5590f850741). Most laptops since about 2018 have one.

1. Download `CtrlPad-…-setup.exe` from the newest beta on the [releases page](https://github.com/iamahsaniqbal/ctrlpad/releases).
2. Open it. It isn't signed yet, so Windows may say *Windows protected your PC*: choose **More info**, then **Run anyway**.

It needs no admin rights and starts when you sign in. To remove it, use *Settings → Apps*.

> [!IMPORTANT]
> **Be one of the first.** This was tested on a real Windows machine, but one without a touchpad, a speaker or a screen that can dim. So sliding a finger, and changing the real volume and brightness, still have to be tried on a laptop. If you try it, please [tell us how it went](https://github.com/iamahsaniqbal/ctrlpad/issues), also if it just works.

<details>
<summary><b>What's different on Windows</b></summary>
<br>

- A mouse pauses too while you hold the key.
- It doesn't respond while an app that runs as admin is in front, like Task Manager.
- Windows' own three- and four-finger gestures keep working while you hold the key.
- Some new laptops have a Copilot key instead of Right Ctrl. Pick another key in the settings.
- The Menu key can't be used.

</details>

## Make it yours

<img src="docs/settings.png" align="right" width="330" alt="The CtrlPad settings window">

Open **CtrlPad** to:

- pick another key: either Ctrl, either Alt, or Menu
- change what each edge does
- add buttons that run any command
- record your own shapes

Changes apply straight away.

### Will it work on my laptop?

**Tested on every change:** Ubuntu 24.04 and 26.04, Debian 12 and 13, Linux Mint 22 (its packages on Ubuntu 24.04), Fedora, Arch and openSUSE Tumbleweed, and the window managers of KDE Plasma, GNOME, Xfce and Sway. [See the results](https://github.com/iamahsaniqbal/ctrlpad/actions/workflows/distros.yml?query=branch%3Amain). These tests use a virtual keyboard, touchpad and speaker.

**Tested on a real laptop:** ThinkPad, Ubuntu 26.04, KDE Plasma 6.6 on Wayland.

**On Linux it needs:** systemd, PipeWire and Python 3.11 or newer. *Show desktop* and *Window overview* need KDE Plasma.

**Won't work:** Ubuntu 22.04 (Python is too old), RHEL and its relatives (no `python3-evdev` package), and systems without systemd, like Alpine or Void.

Tried it on something else? [Tell us how it went](https://github.com/iamahsaniqbal/ctrlpad/issues).

<br clear="right">

## Is it safe?

Something has to watch the keyboard to notice the key you hold. On Linux that's one [small service](ctrlpad/helper.py), kept apart from everything else:

- **Never root.** It runs as a throwaway user and can't gain more rights.
- **Reacts to one key.** Only the Ctrl, Alt or Menu key you chose counts. Nothing else you type is passed on, stored or logged.
- **Cut off.** It has no network, can't open your files, and can't fake typing or clicks.
- **Fails safe.** If it stops, your touchpad goes straight back to normal.

On Windows it's [one file](ctrlpad/winput.py) inside the app. It reacts to one key, stores and logs nothing you type, and never asks for admin rights. Don't run it as admin: anything that can change your settings file could then run commands as admin too. If the app stops, Windows gives the touchpad straight back.

Known limits and how to report a problem: [SECURITY.md](SECURITY.md).

<details>
<summary><b>Something wrong, or want to remove it?</b></summary>
<br>

```bash
journalctl -u ctrlpad-input -n 30             # what the service says
pkill -f "ctrlpad agent"; ctrlpad agent       # run the app and see its messages
sudo apt purge ctrlpad                        # remove it, if you installed the .deb
```

If a finger is already on the touchpad when you hold the key, lift it first. With more than one touchpad, CtrlPad uses the first it finds. Your settings are in `~/.config/ctrlpad/config.json`.

On Windows, the settings are in `%APPDATA%\ctrlpad\config.json` and the messages in `%LOCALAPPDATA%\ctrlpad\log.txt`.

</details>

---

<div align="center">

[GPL-3.0-or-later](LICENSE) · Shapes matched with the [$P recogniser](https://depts.washington.edu/acelab/proj/dollar/pdollar.html) · Inspired by ZincWolf Trackpad for macOS, not connected to it

</div>
