---
id: SPEC-ctrlpad-windows
companions: []
sources: []
---

> **Canonical contract.** This file says what CtrlPad for Windows must do. [stories.yaml](stories.yaml) splits it up and [PLAN.md](PLAN.md) says how it is built.

# CtrlPad for Windows

## Why

CtrlPad only runs on Linux, and most laptops run Windows. An opportunity to capture: the gestures, the map and the settings window are already plain Python and Qt, so Windows users can have the same app from the same repo.

## Capabilities

- **CAP-1**
  - **intent:** The user holds the chosen key alone and the touchpad becomes the control pad; letting go gives the normal touchpad back.
  - **success:** After 0.15 s of holding, the map shows, the pointer stays still and clicks do nothing. After letting go, the pointer moves again and no stray click arrives.
- **CAP-2**
  - **intent:** The user's finger on the touchpad works the edges, buttons and shapes exactly as on Linux.
  - **success:** The same gesture code (`pad.py`) gets the same messages on both systems, from touchpad reports sent whole or split over several reports.
- **CAP-3**
  - **intent:** The user changes volume and brightness, skips through media, and runs every button action.
  - **success:** Each action works on Windows 11, or shows "not available" when the computer lacks it.
- **CAP-4**
  - **intent:** The user changes the settings in the same window as on Linux.
  - **success:** A change is saved and used by the background app without a restart. The window says whether a usable touchpad was found.
- **CAP-5**
  - **intent:** The user installs, updates and removes CtrlPad like any other Windows app, without admin rights.
  - **success:** The installer runs silently and by hand, CtrlPad starts at the next sign-in, and removing it leaves no program files or startup entry.

## Constraints

- Linux behaviour does not change; its tests pass untouched unless a file moved.
- No admin rights, no driver, no service.
- No key other than the chosen Ctrl or Alt key is ever stored, logged or acted on, beyond noticing that some other key was pressed.
- If CtrlPad stops for any reason, the touchpad and mouse go straight back to normal.
- The thread that holds back the mouse never waits for a player, a sound device or a screen: Windows drops a slow hook without saying so.
- Brightness never reaches 0.
- Windows 10 version 1809 or newer, 64-bit.

## Non-goals

- Touchpads without Precision Touchpad support.
- Telling an external mouse from the touchpad while the key is held.
- Holding the Menu key.
- Code signing, the Microsoft Store and winget.
- Stopping three- and four-finger Windows gestures.

## Success signal

- On a Windows 11 laptop, a user installs CtrlPad from the releases page, holds Right Ctrl, slides up the right edge, and hears the volume rise while the pointer stays where it was.

## Assumptions

- Blocking mouse events with a low-level hook also holds back a touchpad's pointer, as in tools that share one mouse between computers. Not yet seen on a real touchpad.

## Open Questions

- Does it work on a real Precision Touchpad? Nothing else can take the beta label off.
