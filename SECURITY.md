# Security

PadLayer has a service that can see the keyboard, so security reports get looked at first.

**Report a problem privately:** use *Report a vulnerability* on this repo's **Security** tab. Please don't open a public issue.

## What must stay true

- The input service (`padlayer/helper.py`) is never root and can't gain privileges.
- It has read-only access to input devices, no network, and no access to your files.
- No key other than the chosen Ctrl, Alt or Menu key is ever sent, stored or logged.
- Only the person at the screen can connect to it.
- If the service or the app dies, the touchpad goes back to normal.

Anything that breaks one of these is a security bug.

## Known limits

- Another program running as you can take over the connection. It would see finger positions while you hold the key, and when you hold it.
- Volume, brightness and skipping work on the lock screen, like media keys. Buttons and shapes don't.
- That relies on the lock screen telling systemd it's locked. KDE and GNOME do; i3lock and swaylock may not.
