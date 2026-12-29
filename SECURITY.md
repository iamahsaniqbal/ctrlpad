# Security

CtrlPad has a part that can see the keyboard, so security reports get looked at first.

**Report a problem privately:** use *Report a vulnerability* on this repo's **Security** tab. Please don't open a public issue.

## What must stay true on Linux

- The input service (`rust/src/input.rs`) is never root and can't gain privileges.
- It has read-only access to input devices, no network, and no access to your files.
- No key other than the chosen Ctrl, Alt or Menu key is ever sent, stored or logged.
- Only the person at the screen can connect to it.
- If the service or the app dies, the touchpad goes back to normal.

## What must stay true on Windows

- CtrlPad never asks for admin rights and installs no driver or service.
- No key other than the chosen Ctrl or Alt key is ever stored, logged or sent anywhere.
- CtrlPad makes no network connections.
- The mouse is only held back while the key is held and for a moment after. If the app dies, Windows gives it back.

Anything that breaks one of these is a security bug.

## Known limits

- On Windows, reading the key is not a separate service, because it would protect nothing there: any program running as you can already see the keyboard.
- The Windows installer isn't signed. Get it only from this repo's releases page.
- On Linux, another program running as you can take over the connection. It would see finger positions while you hold the key, and when you hold it.
- On Linux, volume, brightness and skipping work on the lock screen, like media keys. Buttons and shapes don't.
- That relies on the lock screen telling systemd it's locked. KDE and GNOME do; i3lock and swaylock may not.
