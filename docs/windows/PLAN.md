# CtrlPad for Windows Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CtrlPad on Windows 10 and 11, from this repo, as an installer on the releases page.

**Architecture:** One background process. A new `winput.py` reads the key and the touchpad with Raw Input, holds the mouse back with a low-level hook while the pad is active, and sends the same messages as the Linux input service to the same `Agent`. A new `winsystem.py` does the actions on one worker thread, so the thread with the hook never waits.

**Tech Stack:** Python 3.13, PyQt6, ctypes (Raw Input, HID, hook), comtypes (volume, brightness), winrt (media), PyInstaller, Inno Setup, GitHub Actions `windows-2025`.

**Spec:** [SPEC.md](SPEC.md), stories in [stories.yaml](stories.yaml)

## Global Constraints

- Linux behaviour does not change.
- No admin rights, no driver, no service.
- No key other than the chosen Ctrl or Alt key is stored, logged or acted on, beyond noticing that some other key was pressed.
- `pad.py` keeps no Qt, no devices and no I/O.
- Brightness never goes below 1 %.
- Windows 10 version 1809 (10.0.17763) or newer, 64-bit.
- Every file starts with `# SPDX-License-Identifier: GPL-3.0-or-later`.
- Actions in workflows are pinned by commit, Python packages by hash.

## Review Focus

1. A click that began before the hold: letting go of it must still reach the desktop, or the button stays stuck down (Task 2).
2. The key-up is missed because an admin window or the lock screen took over: the pad must end by itself (Task 2).
3. The settings window saves while the background app reads the same file: neither may fail, because Windows refuses to replace an open file (Task 1).
4. Skipping several times in a row: each skip counts from where the last one landed, not from the player's old position (Task 3).
5. No sound device, no adjustable screen, or no player: the pad still works and says "not available" (Task 3).

## Files

| File | Job |
|---|---|
| `ctrlpad/config.py` | adds `WINDOWS`, `works_here(do)`, the Windows settings folder, safe replace |
| `ctrlpad/levels.py` (new) | the part of `System` both platforms share: levels, slide, skip |
| `ctrlpad/system.py` | Linux actions, now on top of `levels.py` |
| `ctrlpad/winsystem.py` (new) | Windows actions |
| `ctrlpad/winput.py` (new) | Windows key, touchpad and mouse hook |
| `ctrlpad/agent.py`, `settings.py`, `mapview.py`, `__main__.py` | choose the platform's parts |
| `packaging/windows/` (new) | entry script, installer script, icon, hashed requirements, licences of bundled parts |
| `tests/test_winput.py` (new) | gesture rules of `winput.py`, on both systems |
| `tests/test_windows.py` (new) | settings, actions and app on Windows only |
| `tests/real_windows.py` (new) | the installed app on a throwaway Windows machine |

---

### Task 1: Shared code runs on Windows (story 1)

**Files:** Modify `ctrlpad/config.py`, `ctrlpad/mapview.py`, `ctrlpad/settings.py`, `ctrlpad/system.py`, `tests/test_pad.py`. Create `ctrlpad/levels.py`, `tests/test_windows.py`.

**Interfaces — produces:**
- `config.WINDOWS: bool`, `config.works_here(do: str) -> bool`
- `levels.Levels(QObject)`: signal `changed`; `level: dict`, `muted: bool`, `skipped: float`, `_seek: float`, `_sent: dict`, `timer: QTimer`; `slide(what, change)`, `skip(forward)`; subclasses provide `_flush()` and `_unmute()`

- [ ] Failing tests in `tests/test_windows.py`, skipped elsewhere:
  - `test_settings_live_in_appdata`: with `XDG_CONFIG_HOME` unset and `APPDATA=tmp`, `config.path() == tmp/"ctrlpad"/"config.json"`
  - `test_menu_key_is_not_offered`: `"KEY_COMPOSE" not in config.KEYS`
  - `test_every_action_is_offered`: `set(settings.action_choices()) == set(config.ACTIONS)`
  - `test_saving_while_the_file_is_being_read`: a thread holds the file open for 100 ms; `config.save()` succeeds and `config.load()` returns the new settings
  - `test_every_icon_is_drawn`: for each icon name in `ACTIONS`, `EDGE_ACTIONS`, `list-add`, `list-remove`, `media-seek-backward`, `mapview.icon(name, 20, 1.0)` has a visible pixel
- [ ] In `config.py`, replace and read through one retry helper: up to 10 tries, 20 ms apart, on `PermissionError` only. Read as `utf-8-sig`, because Notepad may add a byte order mark.
- [ ] In `mapview.icon()`, draw a glyph from `Segoe Fluent Icons`, or `Segoe MDL2 Assets` on Windows 10.
- [ ] Move `slide`, `skip` and their state from `System` to `Levels` with no change in behaviour.
- [ ] `python3 -m pytest` passes on Linux with `test_agent.py` and `test_helper.py` untouched. Commit.

### Task 2: The key and the touchpad (story 2)

**Files:** Create `ctrlpad/winput.py`, `tests/test_winput.py`.

**Interfaces — produces:**
- `Contact(id: int, x: float, y: float, touching: bool, sure: bool)`, x and y as fractions of the pad
- `Frames().add(count: int, contacts: list[Contact]) -> list[Contact] | None`: puts a frame back together when it arrives in several reports
- `Hold(send, held, clock)`: `key`, `size: tuple | None`, `state`; `on_key(name: str | None, down: bool)`, `on_frame(contacts)`, `tick()`, `swallow(event: str, button: str) -> bool`, `lose_pad()`; `busy: bool`. No Windows calls, so it is tested everywhere.
- `Input(receive)`: the Windows side; `key` property. `touchpad_found() -> bool`
- Messages, the same as `helper.py`: `["start", w, h]`, `["down", x, y]`, `["move", x, y]`, `["up"]`, `["cancel"]`, `["end"]`

- [ ] Failing tests, with a fake clock:
  - hold for 0.15 s → `["start", 100.0, 60.0]`; 0.14 s → nothing
  - another key before 0.15 s → nothing; during the hold → `["cancel"], ["end"]`
  - down, move, up of one finger; a second finger is ignored; the followed finger lifting first → `["cancel"]`, then nothing until all are up
  - a palm (`sure=False`) → `["cancel"]`
  - finger already down when the key is held → nothing until it lifts, then `start`
  - no touchpad (`size=None`) → nothing
  - `held()` turning false without a key-up → `["end"]`
  - key repeat does not start a second hold; a press after a missed key-up does
  - `swallow`: move only while active; button and wheel while active, until the finger lifts, and 0.3 s after; a button-up only when its button-down was swallowed
  - a 3-contact frame sent as counts 3, 0, 0 with one contact each → one frame of 3
- [ ] `Hold`, `Frames`, then `Input`: message-only window, Raw Input for keyboard (01/06) and touchpad (0D/05) with `RIDEV_INPUTSINK | RIDEV_DEVNOTIFY`, `HidP_*` for contacts, `WH_MOUSE_LL` installed only while needed, a 20 ms timer only while `busy`.
- [ ] While Alt is held for the pad, press the unassigned key `0xE8` once, so letting go does not open the window's menu.
- [ ] Tests pass on Linux and Windows. Commit.

### Task 3: Actions (story 3)

**Files:** Create `ctrlpad/winsystem.py`. Test: `tests/test_windows.py`.

**Interfaces — consumes** `Levels`. **Produces** `winsystem.System` with `refresh()`, `run(item) -> bool`, `_flush()`.

- [ ] Failing tests with a fake `_volume`, `_set_brightness` and media session:
  - `slide("brightness", -5)` sends 1, never 0
  - ten quick slides send only the first and the newest volume
  - two skips of 10 s within a second, with the player still reporting 60 s → positions 70 and 80
  - no player → `run(play_pause)` is `False`; no sound device → `level["volume"] is None` and sliding does nothing
  - a player that never answers → `run()` returns within 0.5 s
  - `run(command)` starts the command in the home folder without `QT_PLUGIN_PATH`
- [ ] One `ThreadPoolExecutor(1)` owns all COM and WinRT calls. Results come back through a Qt signal.
- [ ] Screenshot `ms-screenclip:`, desktop `shell:::{3080F90D-D7AD-11D9-BD95-0000947B0257}`, overview `shell:::{3080F90E-D7AD-11D9-BD95-0000947B0257}`: none of them press keys, which would mix with the held one. Commit.

### Task 4: The app and settings window (story 4)

**Files:** Modify `ctrlpad/agent.py`, `ctrlpad/settings.py`, `ctrlpad/__main__.py`. Test: `tests/test_windows.py`.

**Interfaces — consumes** `Input`, `touchpad_found()`, `winsystem.System`. **Produces** `Agent.receive(message: list)`, used by both platforms.

- [ ] Failing tests: messages through `Agent.receive` show and hide the map; a changed key in the file reaches `Input.key`; the settings status says "Ready." or "No Precision Touchpad found on this computer."
- [ ] The packaged app has no console: send errors to `%LOCALAPPDATA%\ctrlpad\log.txt`, one run at a time, so a tester can send it. Commit.

### Task 5: Installer, real test and release (story 5)

**Files:** Create `packaging/windows/{run.py,ctrlpad.iss,ctrlpad.ico,requirements.in,requirements.txt,THIRD-PARTY.txt}`, `tests/real_windows.py`. Modify `.github/workflows/ci.yml`, `build-deb.sh`, `ctrlpad/__init__.py`.

- [ ] `tests/real_windows.py` has two parts, because the machine has no touchpad and the product gets no test-only switch:
  - `app`: the app's code with a real keyboard, mouse hook and map window, and finger reports handed to `Hold.on_frame`. Holding Right Ctrl shows the map, the pointer ignores mouse moves and clicks, tapping a button runs its command, letting go hides the map and frees the pointer.
  - `installed`: the installed `ctrlpad.exe` starts, a second one exits quietly, the settings window opens, and the log has no errors.
- [ ] CI job `windows`: pytest, PyInstaller, Inno Setup, silent install, `real_windows.py`, silent uninstall, check that nothing is left, upload installer and screenshots.
- [ ] Release job waits for both jobs and adds `--prerelease` when the tag contains `-`. Version `0.4.0-beta1`; the .deb uses `0.4.0~beta1`, which sorts before `0.4.0`. Commit.

### Task 6: Words (story 6)

**Files:** Modify `README.md`, `SECURITY.md`, `CONTRIBUTING.md`, `.github/ISSUE_TEMPLATE/bug_report.yml`.

- [ ] README: install on Windows with the SmartScreen note, the beta label, what it needs, what won't work, where the log is. SECURITY: what stays true and what differs on Windows. Commit.

### Finish

- [ ] Reviews by ECC: `python-reviewer`, `security-reviewer`, `silent-failure-hunter`. Fix what is real, re-run every test.
- [ ] Push the branch, open a pull request, wait for CI and Distros, look at the screenshots.
- [ ] Tag `v0.4.0-beta1` and check the published release.
