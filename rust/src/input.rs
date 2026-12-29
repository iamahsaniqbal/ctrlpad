// SPDX-License-Identifier: GPL-3.0-or-later
//! The input service: the only part of CtrlPad that can see the keyboard.
//!
//! It watches for one modifier key. While that key is held it takes the touchpad away from the
//! desktop and sends finger positions to the app of whoever is logged in at the screen.
//! It never sends, stores or logs any other key.
use crate::config::{KEYS, RUN_DIR};
use evdev::raw_stream::RawDevice;
use rustix::event::{PollFd, PollFlags, poll};
use rustix::process::{DumpableBehavior, set_dumpable_behavior};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::io::{self, ErrorKind, Read, Write};
use std::os::fd::{AsFd, BorrowedFd};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use std::{fs, mem};

/// The key must be held alone for this long, so normal shortcuts don't trigger the pad.
const HOLD: Duration = Duration::from_millis(150);
/// shortcut: polls for new devices, use udev events if the wakeups ever matter
pub const SCAN: Duration = Duration::from_secs(5);

// From linux/input-event-codes.h
pub const EV_SYN: u16 = 0;
pub const EV_KEY: u16 = 1;
pub const EV_ABS: u16 = 3;
pub const SYN_REPORT: u16 = 0;
const SYN_DROPPED: u16 = 3;
pub const ABS_X: u16 = 0;
pub const ABS_Y: u16 = 1;
const BTN_MISC: u16 = 0x100;
const BTN_TOOL_PEN: u16 = 0x140;
const BTN_TOOL_FINGER: u16 = 0x145;
pub const BTN_TOUCH: u16 = 0x14a;
/// Five, two, three and four fingers.
const MANY: [u16; 4] = [0x148, 0x14d, 0x14e, 0x14f];
const PROP_POINTER: u16 = 0;
const PROP_DIRECT: u16 = 1;

/// Type, code, value.
pub type Event = (u16, u16, i32);

pub struct Axis {
    pub value: i32,
    pub min: i32,
    pub max: i32,
    /// Units per mm, or 0 if the device doesn't say.
    pub resolution: i32,
}

pub trait Device: AsFd {
    fn name(&self) -> String;
    /// The keys and properties it has.
    fn abilities(&self) -> (Vec<u16>, Vec<u16>);
    fn read(&mut self) -> io::Result<Vec<Event>>;
    fn held(&self) -> io::Result<Vec<u16>>;
    fn axis(&self, code: u16) -> io::Result<Axis>;
    fn grab(&mut self) -> io::Result<()>;
    fn ungrab(&mut self) -> io::Result<()>;
}

impl Device for RawDevice {
    fn name(&self) -> String {
        self.name().unwrap_or("unnamed touchpad").into()
    }

    fn abilities(&self) -> (Vec<u16>, Vec<u16>) {
        let keys = self.supported_keys().map(|keys| keys.iter().map(|key| key.0).collect());
        (keys.unwrap_or_default(), self.properties().iter().map(|property| property.0).collect())
    }

    fn read(&mut self) -> io::Result<Vec<Event>> {
        Ok(self.fetch_events()?.map(|event| (event.event_type().0, event.code(), event.value())).collect())
    }

    fn held(&self) -> io::Result<Vec<u16>> {
        Ok(self.get_key_state()?.iter().map(|key| key.0).collect())
    }

    fn axis(&self, code: u16) -> io::Result<Axis> {
        let info = self.get_abs_state()?[usize::from(code)];
        Ok(Axis { value: info.value, min: info.minimum, max: info.maximum, resolution: info.resolution })
    }

    fn grab(&mut self) -> io::Result<()> {
        RawDevice::grab(self)
    }

    fn ungrab(&mut self) -> io::Result<()> {
        RawDevice::ungrab(self)
    }
}

pub fn is_touchpad(keys: &[u16], props: &[u16]) -> bool {
    keys.contains(&BTN_TOUCH)
        && keys.contains(&BTN_TOOL_FINGER)
        && !keys.contains(&BTN_TOOL_PEN)
        && props.contains(&PROP_POINTER)
        && !props.contains(&PROP_DIRECT)
}

/// Follows one finger using the kernel's single-touch events, which every touchpad has.
struct Touchpad<D> {
    dev: D,
    x: Axis,
    y: Axis,
    /// Size in mm.
    w: f64,
    h: f64,
    touch: bool,
    many: Vec<u16>,
    down: bool,
    ignore: bool,
}

impl<D: Device> Touchpad<D> {
    fn new(dev: D) -> io::Result<Self> {
        let (x, y) = (dev.axis(ABS_X)?, dev.axis(ABS_Y)?);
        let (across, along) = (f64::from((x.max - x.min).max(1)), f64::from((y.max - y.min).max(1)));
        let w = if x.resolution > 0 { across / f64::from(x.resolution) } else { 100.0 };
        let h = if y.resolution > 0 { along / f64::from(y.resolution) } else { w * along / across };
        let mut pad = Self { dev, x, y, w, h, touch: false, many: Vec::new(), down: false, ignore: false };
        pad.reset()?;
        Ok(pad)
    }

    /// Forget queued events and read where things stand right now.
    fn reset(&mut self) -> io::Result<()> {
        while !waiting_for_more(self.dev.read())?.is_empty() {}
        (self.down, self.ignore) = (false, false);
        self.read_state()
    }

    fn read_state(&mut self) -> io::Result<()> {
        (self.x, self.y) = (self.dev.axis(ABS_X)?, self.dev.axis(ABS_Y)?);
        let held = self.dev.held()?;
        self.touch = held.contains(&BTN_TOUCH);
        self.many = MANY.into_iter().filter(|key| held.contains(key)).collect();
        Ok(())
    }

    fn at(&self, kind: &str) -> Value {
        let part = |axis: &Axis| {
            let part = f64::from(axis.value - axis.min) / f64::from((axis.max - axis.min).max(1));
            (part.clamp(0.0, 1.0) * 10_000.0).round() / 10_000.0
        };
        json!([kind, part(&self.x), part(&self.y)])
    }

    fn read(&mut self) -> io::Result<Vec<Value>> {
        let (mut out, mut had_many) = (Vec::new(), !self.many.is_empty());
        for event in waiting_for_more(self.dev.read())? {
            match event {
                (EV_ABS, ABS_X, value) => self.x.value = value,
                (EV_ABS, ABS_Y, value) => self.y.value = value,
                (EV_KEY, BTN_TOUCH, value) => self.touch = value != 0,
                (EV_KEY, code, value) if MANY.contains(&code) => {
                    self.many.retain(|&key| key != code);
                    if value != 0 {
                        self.many.push(code);
                    }
                }
                (EV_SYN, SYN_DROPPED, _) => self.read_state()?,
                (EV_SYN, SYN_REPORT, _) => {
                    if !self.touch {
                        if self.down {
                            out.push(json!(["up"]));
                        }
                        (self.down, self.ignore) = (false, false);
                    } else if had_many && self.many.is_empty() {
                        // The position may now belong to a different finger: wait for a clean start.
                        if self.down {
                            out.push(json!(["cancel"]));
                        }
                        (self.down, self.ignore) = (false, true);
                    } else if !self.ignore {
                        out.push(self.at(if self.down { "move" } else { "down" }));
                        self.down = true;
                    }
                    had_many = !self.many.is_empty();
                }
                _ => {}
            }
        }
        Ok(out)
    }
}

/// Nothing to read right now isn't a failure.
fn waiting_for_more(read: io::Result<Vec<Event>>) -> io::Result<Vec<Event>> {
    match read {
        Err(error) if error.kind() == ErrorKind::WouldBlock => Ok(Vec::new()),
        other => other,
    }
}

struct Client {
    sock: UnixStream,
    /// The code of the key to watch.
    key: Option<u16>,
    buffer: Vec<u8>,
}

/// The touchpad is only taken or given back with no finger on it. Otherwise the desktop misses
/// the lift and believes a finger is still there.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum State {
    Idle,
    /// The key is down, waiting for `HOLD`.
    Armed,
    /// For a finger to lift.
    Waiting,
    Active,
    /// The key is up, waiting for the finger to lift.
    Draining,
}

/// Device number and creation: the same path can be another device later.
pub type Ident = (PathBuf, u64);
type Finder<D> = Box<dyn FnMut(&[Ident]) -> Vec<(Ident, D)>>;

/// Everything outside that a test replaces.
pub struct World<D> {
    /// Devices that aren't in the list yet.
    pub find: Finder<D>,
    /// uid of the person at the screen, or None.
    pub user: Box<dyn Fn() -> Option<u32>>,
    pub clock: Box<dyn Fn() -> Instant>,
}

/// What has something to read.
#[derive(Clone)]
enum Source {
    Server,
    Keyboard(Ident),
    Touchpad,
    Client(u32),
}

pub struct Service<D> {
    world: World<D>,
    server: UnixListener,
    folder: PathBuf,
    pub state: State,
    deadline: Instant,
    next_scan: Instant,
    known: Vec<Ident>,
    keyboards: BTreeMap<Ident, D>,
    pad: Option<Touchpad<D>>,
    /// By uid.
    clients: BTreeMap<u32, Client>,
    /// Who the current hold is for, on which keyboard, with which key.
    holder: Option<(u32, Ident, u16)>,
}

impl<D: Device> Service<D> {
    pub fn new(server: UnixListener, folder: PathBuf, world: World<D>) -> io::Result<Self> {
        let now = (world.clock)();
        let service = Self {
            world,
            server,
            folder,
            state: State::Idle,
            deadline: now,
            next_scan: now,
            known: Vec::new(),
            keyboards: BTreeMap::new(),
            pad: None,
            clients: BTreeMap::new(),
            holder: None,
        };
        service.note_touchpad("")?;
        Ok(service)
    }

    pub fn step(&mut self, longest: Duration) -> io::Result<()> {
        let now = (self.world.clock)();
        let mut wait = self.next_scan.saturating_duration_since(now).min(longest);
        if self.state == State::Armed {
            wait = wait.min(self.deadline.saturating_duration_since(now));
        } else if matches!(self.state, State::Waiting | State::Active) {
            wait = wait.min(Duration::from_secs(1));
        }
        for source in self.ready(wait)? {
            match source {
                Source::Server => self.on_connect(),
                Source::Keyboard(ident) => self.on_key(&ident),
                Source::Touchpad => self.on_touch()?,
                Source::Client(uid) => self.on_client(uid),
            }
        }
        if (self.world.clock)() >= self.next_scan {
            self.scan()?;
        }
        if matches!(self.state, State::Waiting | State::Active) && !self.key_is_held() {
            self.release()?; // the key-up never reached us
        }
        if self.state == State::Armed && (self.world.clock)() >= self.deadline {
            self.take()?;
        }
        Ok(())
    }

    fn ready(&self, wait: Duration) -> io::Result<Vec<Source>> {
        let mut sources: Vec<(Source, BorrowedFd)> = vec![(Source::Server, self.server.as_fd())];
        sources.extend(self.keyboards.iter().map(|(ident, dev)| (Source::Keyboard(ident.clone()), dev.as_fd())));
        sources.extend(self.clients.iter().map(|(&uid, client)| (Source::Client(uid), client.sock.as_fd())));
        if let Some(pad) = &self.pad
            && matches!(self.state, State::Waiting | State::Active | State::Draining)
        {
            sources.push((Source::Touchpad, pad.dev.as_fd()));
        }
        let mut fds: Vec<PollFd> = sources.iter().map(|(_, fd)| PollFd::from_borrowed_fd(*fd, PollFlags::IN)).collect();
        // Rounded up, or it would spin through the last part of a millisecond.
        let timeout = (wait + Duration::from_micros(999)).as_millis();
        match poll(&mut fds, Some(&Duration::from_millis(timeout as u64).try_into().map_err(io::Error::other)?)) {
            Ok(_) | Err(rustix::io::Errno::INTR) => {}
            Err(error) => return Err(error.into()),
        }
        Ok(sources.iter().zip(&fds).filter(|(_, fd)| !fd.revents().is_empty()).map(|(source, _)| source.0.clone()).collect())
    }

    // Devices

    fn scan(&mut self) -> io::Result<()> {
        self.next_scan = (self.world.clock)() + SCAN;
        for (ident, dev) in (self.world.find)(&self.known) {
            self.known.push(ident.clone());
            let (keys, props) = dev.abilities();
            // shortcut: one touchpad, the first found; add a chooser if people plug in a second
            if self.pad.is_none() && is_touchpad(&keys, &props) {
                let name = dev.name();
                match Touchpad::new(dev) {
                    Ok(pad) => {
                        self.pad = Some(pad);
                        self.note_touchpad(&name)?;
                    }
                    Err(error) => println!("touchpad: can't use {name}: {error}"),
                }
            } else if KEYS.iter().any(|(_, _, code)| keys.contains(code)) {
                self.keyboards.insert(ident, dev);
            }
        }
        Ok(())
    }

    /// Lets the settings window say which touchpad is in use.
    fn note_touchpad(&self, name: &str) -> io::Result<()> {
        fs::write(self.folder.join("touchpad"), name)?;
        println!("touchpad: {}", if name.is_empty() { "none yet" } else { name });
        Ok(())
    }

    fn key_is_held(&self) -> bool {
        self.holder.as_ref().is_some_and(|(_, keyboard, code)| {
            self.keyboards.get(keyboard).is_some_and(|dev| dev.held().is_ok_and(|held| held.contains(code)))
        })
    }

    // Keyboard

    fn on_key(&mut self, ident: &Ident) {
        let Some(events) = self.keyboards.get_mut(ident).map(|dev| waiting_for_more(dev.read())) else { return };
        let ours = self.holder.as_ref().is_some_and(|holder| holder.1 == *ident);
        let Ok(events) = events else {
            self.keyboards.remove(ident); // unplugged
            if ours {
                self.release_quietly();
            }
            return;
        };
        for (kind, code, value) in events {
            if kind != EV_KEY || code >= BTN_MISC || value == 2 {
                continue;
            }
            match self.state {
                State::Idle if value == 1 && KEYS.iter().any(|known| known.2 == code) => self.arm(ident, code),
                State::Idle | State::Draining => {}
                _ if value == 1 => {
                    // Part of a normal shortcut. Before `Active` the app was never told, and shouldn't be.
                    if self.state == State::Active {
                        self.send(&json!(["cancel"]));
                    }
                    self.release_quietly();
                }
                _ if self.holder.as_ref().is_some_and(|holder| holder.1 == *ident && holder.2 == code) => {
                    self.release_quietly();
                }
                _ => {}
            }
        }
    }

    fn arm(&mut self, ident: &Ident, code: u16) {
        if let Some(uid) = (self.world.user)().filter(|_| self.pad.is_some())
            && self.clients.get(&uid).is_some_and(|client| client.key == Some(code))
        {
            self.holder = Some((uid, ident.clone(), code));
            (self.state, self.deadline) = (State::Armed, (self.world.clock)() + HOLD);
        }
    }

    // Touchpad

    fn take(&mut self) -> io::Result<()> {
        let Some(pad) = &mut self.pad else { return Ok(()) };
        self.state = State::Waiting;
        match pad.reset() {
            Ok(()) if pad.touch => Ok(()),
            Ok(()) => self.grab(),
            Err(_) => self.lose_pad(),
        }
    }

    fn grab(&mut self) -> io::Result<()> {
        let Some(pad) = &mut self.pad else { return Ok(()) };
        if pad.dev.grab().and_then(|()| pad.reset()).is_err() {
            return self.lose_pad();
        }
        if pad.touch {
            // A finger landed just before we took it: wait for the next lift.
            return if pad.dev.ungrab().is_err() { self.lose_pad() } else { Ok(()) };
        }
        self.state = State::Active;
        let tenth = |mm: f64| (mm * 10.0).round() / 10.0;
        let start = json!(["start", tenth(pad.w), tenth(pad.h)]);
        self.send(&start);
        Ok(())
    }

    /// The key is up, or something else means we should stop.
    fn release(&mut self) -> io::Result<()> {
        match self.state {
            State::Active => {
                self.state = State::Draining; // before sending: a failed send comes back here
                self.send(&json!(["end"]));
                if self.state == State::Draining {
                    self.give_back()?;
                }
            }
            State::Waiting | State::Armed => self.state = State::Idle,
            State::Idle | State::Draining => {}
        }
        Ok(())
    }

    /// Only the note for the settings window can fail, which must not keep the touchpad from the desktop.
    fn release_quietly(&mut self) {
        if let Err(error) = self.release() {
            println!("{error}");
        }
    }

    /// Does nothing while a finger is down; called again on the next touchpad event.
    fn give_back(&mut self) -> io::Result<()> {
        let Some(pad) = &mut self.pad else { return Ok(()) };
        // Ask the device: a touch may have landed that we haven't read yet.
        match pad.dev.held() {
            Ok(held) if held.contains(&BTN_TOUCH) => Ok(()),
            Ok(_) if pad.dev.ungrab().is_ok() => {
                self.state = State::Idle;
                Ok(())
            }
            _ => self.lose_pad(),
        }
    }

    fn on_touch(&mut self) -> io::Result<()> {
        let Some(pad) = &mut self.pad else { return Ok(()) };
        let Ok(messages) = pad.read() else { return self.lose_pad() };
        if self.state == State::Waiting && !pad.touch {
            return self.grab();
        }
        if self.state == State::Active {
            for message in messages {
                self.send(&message);
            }
        }
        if self.state == State::Draining {
            return self.give_back();
        }
        Ok(())
    }

    /// Unplugged or broken. Closing it also gives it back to the desktop.
    fn lose_pad(&mut self) -> io::Result<()> {
        // Look at everything else again, there may be a second one.
        self.known = self.keyboards.keys().cloned().collect();
        (self.pad, self.state) = (None, State::Idle);
        self.send(&json!(["cancel"]));
        self.send(&json!(["end"]));
        self.note_touchpad("")
    }

    // Apps

    fn on_connect(&mut self) {
        let Ok((sock, _)) = self.server.accept() else { return };
        let Ok(uid) = rustix::net::sockopt::socket_peercred(&sock).map(|peer| peer.uid.as_raw()) else { return };
        // Anyone else's app keeps trying, and gets in when they're at the screen.
        if (self.world.user)() == Some(uid) && sock.set_nonblocking(true).is_ok() {
            self.drop_client(uid);
            self.clients.insert(uid, Client { sock, key: None, buffer: Vec::new() });
        }
    }

    /// An app can only say which of the allowed modifier keys to watch.
    fn on_client(&mut self, uid: u32) {
        if self.clients.get_mut(&uid).is_some_and(|client| client.listen().is_none()) {
            self.drop_client(uid);
        }
    }

    fn drop_client(&mut self, uid: u32) {
        if self.clients.remove(&uid).is_some() && self.holder.as_ref().is_some_and(|holder| holder.0 == uid) {
            self.release_quietly();
        }
    }

    fn send(&mut self, message: &Value) {
        let Some(uid) = self.holder.as_ref().map(|holder| holder.0) else { return };
        if let Some(client) = self.clients.get_mut(&uid)
            && client.sock.write_all(format!("{message}\n").as_bytes()).is_err()
        {
            self.drop_client(uid); // gone, or too slow to keep up
        }
    }

    #[cfg(test)]
    pub fn devices(&self) -> (usize, bool, usize) {
        (self.keyboards.len(), self.pad.is_some(), self.clients.len())
    }
}

impl Client {
    /// None if it's gone or says something it shouldn't.
    fn listen(&mut self) -> Option<()> {
        let mut data = [0; 256];
        let count = match self.sock.read(&mut data) {
            Ok(count) if count > 0 => count,
            // It was the app before this one that said something.
            Err(error) if error.kind() == ErrorKind::WouldBlock => return Some(()),
            _ => return None,
        };
        self.buffer.extend_from_slice(&data[..count]);
        if self.buffer.len() > 256 {
            return None;
        }
        while let Some(end) = self.buffer.iter().position(|&byte| byte == b'\n') {
            let rest = self.buffer.split_off(end + 1);
            let line: Value = serde_json::from_slice(&mem::replace(&mut self.buffer, rest)).ok()?;
            self.key = Some(KEYS.iter().find(|known| line["key"] == known.0)?.2);
        }
        Some(())
    }
}

/// Not evdev's own list: it opens devices for writing first, and we only get to read.
fn find(folder: &Path, known: &[Ident]) -> Vec<(Ident, RawDevice)> {
    let mut paths: Vec<PathBuf> = fs::read_dir(folder).into_iter().flatten().flatten().map(|entry| entry.path()).collect();
    paths.retain(|path| path.file_name().is_some_and(|name| name.to_string_lossy().starts_with("event")));
    paths.sort();
    let open = |path: PathBuf| {
        let ident = (path.clone(), fs::metadata(&path).ok()?.ino());
        if known.contains(&ident) {
            return None;
        }
        let file = fs::OpenOptions::new().read(true).custom_flags(rustix::fs::OFlags::NONBLOCK.bits() as i32).open(path);
        Some((ident, RawDevice::from_fd(file.ok()?.into()).ok()?))
    };
    paths.into_iter().filter_map(open).collect()
}

/// Asks systemd who is at the screen.
fn active_user() -> io::Result<impl Fn() -> Option<u32>> {
    use std::ffi::{c_char, c_int};
    type SeatGetActive = unsafe extern "C" fn(*const c_char, *mut *mut c_char, *mut u32) -> c_int;
    // SAFETY: loading systemd's library runs nothing but its own start-up code.
    let systemd = unsafe { libloading::Library::new("libsystemd.so.0") }.map_err(io::Error::other)?;
    // SAFETY: the type is the one in sd-login(3).
    let ask = *unsafe { systemd.get::<SeatGetActive>(b"sd_seat_get_active\0") }.map_err(io::Error::other)?;
    Ok(move || {
        let _loaded = &systemd; // `ask` points into it
        let mut uid = 0;
        // SAFETY: the name ends in a zero byte, the session may be null, and `uid` outlives the call.
        let found = unsafe { ask(c"seat0".as_ptr(), std::ptr::null_mut(), &mut uid) };
        (found >= 0).then_some(uid)
    })
}

pub fn main() -> io::Result<()> {
    // If this ever crashes, the last keys that were pressed must not end up in a file.
    set_dumpable_behavior(DumpableBehavior::NotDumpable)?;
    let folder = PathBuf::from(RUN_DIR);
    let path = folder.join("input.sock");
    if path.exists() {
        fs::remove_file(&path)?;
    }
    let server = UnixListener::bind(&path)?;
    // Anyone may connect; only the person at the screen gets in.
    fs::set_permissions(&path, fs::Permissions::from_mode(0o666))?;
    let world = World {
        find: Box::new(|known| find(Path::new("/dev/input"), known)),
        user: Box::new(active_user()?),
        clock: Box::new(Instant::now),
    };
    let mut service = Service::new(server, folder, world)?;
    loop {
        service.step(SCAN)?;
    }
}
