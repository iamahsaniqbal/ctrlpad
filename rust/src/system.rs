// SPDX-License-Identifier: GPL-3.0-or-later
//! Does things on the computer: volume, brightness, media, desktop actions, commands.
use crate::config::{self, Action, Item};
use crate::levels::{Levels, Order};
use serde::Serialize;
use std::collections::HashMap;
use std::io::Read;
use std::os::fd::{AsFd, BorrowedFd};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::Duration;
use std::{fs, thread};
use zbus::blocking::{Connection, connection::Builder};
use zbus::message::{Flags, Message};
use zbus::zvariant::{DynamicType, OwnedValue, Value};

const LOGIN: &str = "org.freedesktop.login1";
const SESSION: &str = "/org/freedesktop/login1/session/auto";
const PORTAL: &str = "org.freedesktop.portal.Desktop";
const PORTAL_PATH: &str = "/org/freedesktop/portal/desktop";
/// Where every desktop keeps its font, not only GNOME.
const DESKTOP: &str = "org.gnome.desktop.interface";
const MPRIS: &str = "org.mpris.MediaPlayer2";
const PLAYER: &str = "org.mpris.MediaPlayer2.Player";
const PLAYER_PATH: &str = "/org/mpris/MediaPlayer2";
const PROPERTIES: &str = "org.freedesktop.DBus.Properties";
const SINK: &str = "@DEFAULT_AUDIO_SINK@";
/// A hung player must not freeze the pad.
const PATIENCE: Duration = Duration::from_millis(300);

/// Everything the background app does to the computer, so that tests can replace it.
pub trait Computer {
    /// Reads the levels. The volume may come later.
    fn refresh(&mut self, levels: &mut Levels);
    /// Whether the last volume has arrived.
    fn idle(&self) -> bool;
    fn send(&mut self, order: Order);
    /// Runs a button or shape. False if it couldn't.
    fn run(&mut self, item: &Item) -> bool;
}

pub struct System {
    session: Option<Connection>,
    system: Option<Connection>,
    backlight: Option<PathBuf>,
    /// It takes about 50 ms a call, so only the newest volume is sent.
    wpctl: Option<Child>,
}

/// The kernel says to prefer firmware over platform over raw.
pub fn find_backlight(root: &Path) -> Option<PathBuf> {
    let mut found: Vec<PathBuf> = fs::read_dir(root).ok()?.flatten().map(|entry| entry.path()).collect();
    found.sort();
    let kind = |path: &Path| fs::read_to_string(path.join("type")).unwrap_or_default();
    ["firmware", "platform", "raw"].iter().find_map(|wanted| found.iter().find(|path| kind(path).trim() == *wanted).cloned())
}

fn number(path: &Path) -> Option<f64> {
    fs::read_to_string(path).ok()?.trim().parse().ok()
}

/// Starts a program that outlives us.
pub fn start(program: &str, args: &[&str]) -> bool {
    let mut command = Command::new(program);
    command.args(args).current_dir(config::home()).stdin(Stdio::null()).process_group(0);
    // Someone has to collect it when it ends.
    command.spawn().map(|mut child| thread::spawn(move || child.wait())).is_ok()
}

fn wpctl(args: &[&str]) -> Option<Child> {
    // LC_ALL: decimal points, not commas
    Command::new("wpctl").args(args).env("LC_ALL", "C").stdin(Stdio::null()).stdout(Stdio::piped()).spawn().ok()
}

fn get(bus: Option<&Connection>, service: &str, path: &str, interface: &str, property: &str) -> Option<OwnedValue> {
    let reply = bus?.call_method(Some(service), path, Some(PROPERTIES), "Get", &(interface, property));
    reply.ok()?.body().deserialize().ok()
}

/// Sends without waiting for an answer.
fn tell<B: Serialize + DynamicType>(bus: Option<&Connection>, service: &str, path: &str, interface: &str, method: &str, body: &B) -> bool {
    let send = || {
        let message = Message::method_call(path, method)?.destination(service)?.interface(interface)?;
        bus.ok_or(zbus::Error::InvalidReply)?.send(&message.with_flags(Flags::NoReplyExpected)?.build(body)?)
    };
    send().is_ok()
}

fn connect(bus: zbus::Result<Builder>) -> Option<Connection> {
    bus.ok()?.method_timeout(PATIENCE).build().ok()
}

/// What the user picked for the whole desktop.
#[derive(Default)]
pub struct Look {
    /// Red, green and blue, from 0 to 1.
    pub accent: Option<(f64, f64, f64)>,
    /// The size of normal text, in pixels at a scale of 100%.
    pub text: Option<f64>,
}

impl Look {
    pub fn now() -> Self {
        Self::ask(connect(Builder::session()).as_ref())
    }

    fn ask(bus: Option<&Connection>) -> Self {
        let setting = |group: &str, name: &str| -> Option<OwnedValue> {
            let reply = bus?.call_method(Some(PORTAL), PORTAL_PATH, Some("org.freedesktop.portal.Settings"), "ReadOne", &(group, name));
            reply.ok()?.body().deserialize().ok()
        };
        let accent = || {
            let (red, green, blue) = setting("org.freedesktop.appearance", "accent-color")?.try_into().ok()?;
            // Out of range means that nobody picked one.
            [red, green, blue].iter().all(|part| (0.0..=1.0).contains(part)).then_some((red, green, blue))
        };
        let text = || {
            let font: String = setting(DESKTOP, "font-name")?.try_into().ok()?; // Noto Sans 10
            let size: f64 = font.split_whitespace().last()?.parse().ok()?;
            let larger = setting(DESKTOP, "text-scaling-factor").and_then(|larger| larger.try_into().ok()).unwrap_or(1.0);
            Some((size * larger * 96.0 / 72.0).clamp(9.0, 40.0))
        };
        Self { accent: accent(), text: text() }
    }
}

impl System {
    pub fn new() -> Self {
        Self {
            session: connect(Builder::session()),
            system: connect(Builder::system()),
            backlight: find_backlight(Path::new("/sys/class/backlight")),
            wpctl: None,
        }
    }

    /// Ready to read when `wpctl` is done.
    pub fn wpctl_output(&self) -> Option<BorrowedFd<'_>> {
        Some(self.wpctl.as_ref()?.stdout.as_ref()?.as_fd())
    }

    pub fn wpctl_done(&mut self, levels: &mut Levels) {
        let Some(mut child) = self.wpctl.take() else { return };
        let mut text = String::new();
        if let Some(mut output) = child.stdout.take() {
            let _ = output.read_to_string(&mut text); // anything unreadable is the same as no volume
        }
        let _ = child.wait();
        let words: Vec<&str> = text.split_whitespace().collect(); // Volume: 0.85 [MUTED]
        if let ["Volume:", level, rest @ ..] = words.as_slice() {
            (levels.volume, levels.muted) = (level.parse().ok(), rest.contains(&"[MUTED]"));
            levels.sent_volume = levels.volume;
        } else {
            levels.due.get_or_insert_with(std::time::Instant::now); // a newer volume may be waiting
        }
    }

    /// Asks what the desktop looks like. Not every desktop answers, or answers soon.
    pub fn ask_look(&self, answer: impl FnOnce(Look) + Send + 'static) {
        let bus = self.session.clone();
        thread::spawn(move || answer(Look::ask(bus.as_ref())));
    }

    fn locked(&self) -> bool {
        let hint = get(self.system.as_ref(), LOGIN, SESSION, "org.freedesktop.login1.Session", "LockedHint");
        hint.and_then(|hint| hint.try_into().ok()).unwrap_or(true) // if we can't tell, play safe
    }

    fn screenshot(&self) -> bool {
        let options = HashMap::from([("interactive", Value::from(true))]);
        let portal = |bus: &Connection| {
            let screenshot = "org.freedesktop.portal.Screenshot";
            bus.call_method(Some(PORTAL), PORTAL_PATH, Some(screenshot), "Screenshot", &("", &options)).is_ok()
        };
        start("spectacle", &["--region"]) || self.session.as_ref().is_some_and(portal)
    }

    fn kwin(&self, shortcut: &str) -> bool {
        let (service, interface) = ("org.kde.kglobalaccel", "org.kde.kglobalaccel.Component");
        let invoke =
            |bus: &Connection| bus.call_method(Some(service), "/component/kwin", Some(interface), "invokeShortcut", &(shortcut,)).is_ok();
        self.session.as_ref().is_some_and(invoke)
    }

    /// The player that is playing, or else the first one there is.
    fn player(&self) -> Option<String> {
        let bus = self.session.as_ref();
        let dbus = "org.freedesktop.DBus";
        let reply = bus?.call_method(Some(dbus), "/org/freedesktop/DBus", Some(dbus), "ListNames", &()).ok()?;
        let mut names: Vec<String> = reply.body().deserialize().ok()?;
        names.retain(|name| name.strip_prefix(MPRIS).is_some_and(|rest| rest.starts_with('.')) && !name.ends_with(".playerctld"));
        let playing = |name: &String| {
            let status = get(bus, name, PLAYER_PATH, PLAYER, "PlaybackStatus");
            status.is_some_and(|status| matches!(&*status, Value::Str(text) if text == "Playing"))
        };
        names.iter().find(|name| playing(name)).or(names.first()).cloned()
    }

    fn media<B: Serialize + DynamicType>(&self, method: &str, body: &B) -> bool {
        self.player().is_some_and(|name| tell(self.session.as_ref(), &name, PLAYER_PATH, PLAYER, method, body))
    }

    fn set_brightness(&self, level: f64) -> Option<()> {
        let light = self.backlight.as_ref()?;
        let value = (level * number(&light.join("max_brightness"))?).round_ties_even().max(1.0) as u32;
        // logind lets the person at the screen do this without extra rights
        let body = ("backlight", light.file_name()?.to_str()?, value);
        tell(self.system.as_ref(), LOGIN, SESSION, "org.freedesktop.login1.Session", "SetBrightness", &body).then_some(())
    }
}

impl Computer for System {
    fn refresh(&mut self, levels: &mut Levels) {
        if let Some(light) = &self.backlight {
            let (now, top) = (number(&light.join("brightness")), number(&light.join("max_brightness")));
            levels.brightness = now.zip(top.filter(|&top| top > 0.0)).map(|(now, top)| now / top);
            levels.sent_brightness = levels.brightness;
        }
        if self.idle() {
            self.wpctl = wpctl(&["get-volume", SINK]);
        }
    }

    fn idle(&self) -> bool {
        self.wpctl.is_none()
    }

    fn send(&mut self, order: Order) {
        // Nothing to tell the user if one of these fails: the next slide tries again.
        match order {
            Order::Seek(micro) => _ = self.media("Seek", &(micro,)),
            Order::Brightness(level) => _ = self.set_brightness(level),
            Order::Volume(level) => self.wpctl = wpctl(&["set-volume", SINK, &format!("{level:.3}")]),
            Order::Unmute => _ = start("wpctl", &["set-mute", SINK, "0"]),
        }
    }

    fn run(&mut self, item: &Item) -> bool {
        if self.locked() {
            return false;
        }
        match item.action {
            Action::Command => !item.command.is_empty() && start("/bin/sh", &["-c", &item.command]),
            Action::Mute => start("wpctl", &["set-mute", SINK, "toggle"]),
            Action::PlayPause => self.media("PlayPause", &()),
            Action::Next => self.media("Next", &()),
            Action::Previous => self.media("Previous", &()),
            Action::Screenshot => self.screenshot(),
            Action::ShowDesktop => self.kwin("Show Desktop"),
            Action::Overview => self.kwin("Overview"),
        }
    }
}
