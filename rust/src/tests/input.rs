// SPDX-License-Identifier: GPL-3.0-or-later
//! Drives the real input service with a fake keyboard, touchpad, clock and app.
use crate::input::{
    ABS_X, ABS_Y, Axis, BTN_TOUCH, Device, EV_ABS, EV_KEY, EV_SYN, Event, Ident, SCAN, SYN_REPORT, Service, State, World, is_touchpad,
};
use serde_json::{Value, json};
use std::cell::{Cell, RefCell};
use std::collections::BTreeSet;
use std::io::{self, Read, Write};
use std::os::fd::{AsFd, BorrowedFd};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::rc::Rc;
use std::time::{Duration, Instant};

const CTRL: u16 = 97;
const C: u16 = 46;
const FINGER: u16 = 0x145;
const PEN: u16 = 0x140;
const TWO: u16 = 0x14d;
const SYN: Event = (EV_SYN, SYN_REPORT, 0);

struct State_ {
    name: &'static str,
    keys: Vec<u16>,
    props: Vec<u16>,
    queue: Vec<Event>,
    held: BTreeSet<u16>,
    at: (i32, i32),
    grabbed: bool,
    gone: bool,
}

/// The test and the service look at the same one.
#[derive(Clone)]
struct Fake {
    state: Rc<RefCell<State_>>,
    wake: Rc<(UnixStream, UnixStream)>,
}

impl Fake {
    fn new(name: &'static str, keys: &[u16], props: &[u16]) -> Self {
        let wake = UnixStream::pair().unwrap();
        wake.0.set_nonblocking(true).unwrap();
        let (keys, props, held) = (keys.to_vec(), props.to_vec(), BTreeSet::new());
        let state = State_ { name, keys, props, queue: Vec::new(), held, at: (0, 0), grabbed: false, gone: false };
        Self { state: Rc::new(RefCell::new(state)), wake: Rc::new(wake) }
    }

    fn touchpad(name: &'static str) -> Self {
        Self::new(name, &[BTN_TOUCH, FINGER], &[0])
    }

    fn push(&self, events: &[Event]) {
        let mut state = self.state.borrow_mut();
        for &(kind, code, value) in events {
            match (kind, code) {
                (EV_KEY, _) if value != 0 => _ = state.held.insert(code),
                (EV_KEY, _) => _ = state.held.remove(&code),
                (EV_ABS, ABS_X) => state.at.0 = value,
                (EV_ABS, ABS_Y) => state.at.1 = value,
                _ => {}
            }
            state.queue.push((kind, code, value));
        }
        (&self.wake.1).write_all(b"x").unwrap();
    }

    fn unplug(&self) {
        self.state.borrow_mut().gone = true;
        (&self.wake.1).write_all(b"x").unwrap();
    }

    fn grabbed(&self) -> bool {
        self.state.borrow().grabbed
    }

    fn check(&self) -> io::Result<()> {
        if self.state.borrow().gone { Err(io::Error::from_raw_os_error(19)) } else { Ok(()) }
    }
}

impl AsFd for Fake {
    fn as_fd(&self) -> BorrowedFd<'_> {
        self.wake.0.as_fd()
    }
}

impl Device for Fake {
    fn name(&self) -> String {
        self.state.borrow().name.into()
    }

    fn abilities(&self) -> (Vec<u16>, Vec<u16>) {
        (self.state.borrow().keys.clone(), self.state.borrow().props.clone())
    }

    fn read(&mut self) -> io::Result<Vec<Event>> {
        self.check()?;
        let _ = (&self.wake.0).read(&mut [0; 4096]);
        let events = std::mem::take(&mut self.state.borrow_mut().queue);
        if events.is_empty() { Err(io::ErrorKind::WouldBlock.into()) } else { Ok(events) }
    }

    fn held(&self) -> io::Result<Vec<u16>> {
        self.check()?;
        Ok(self.state.borrow().held.iter().copied().collect())
    }

    fn axis(&self, code: u16) -> io::Result<Axis> {
        self.check()?;
        let at = self.state.borrow().at;
        let (value, max) = if code == ABS_X { (at.0, 1000) } else { (at.1, 500) };
        Ok(Axis { value, min: 0, max, resolution: 10 })
    }

    fn grab(&mut self) -> io::Result<()> {
        self.check()?;
        let mut state = self.state.borrow_mut();
        assert!(!state.grabbed && !state.held.contains(&BTN_TOUCH), "taken with a finger on it");
        state.grabbed = true;
        Ok(())
    }

    fn ungrab(&mut self) -> io::Result<()> {
        self.check()?;
        let mut state = self.state.borrow_mut();
        assert!(state.grabbed && !state.held.contains(&BTN_TOUCH), "given back with a finger on it");
        state.grabbed = false;
        Ok(())
    }
}

struct Rig {
    now: Rc<Cell<Instant>>,
    uid: Rc<Cell<u32>>,
    asked: Rc<Cell<u32>>,
    new: Rc<RefCell<Vec<(Ident, Fake)>>>,
    kbd: Fake,
    pad: Fake,
    folder: PathBuf,
    service: Service<Fake>,
    app: UnixStream,
}

impl Rig {
    fn new(name: &str) -> Self {
        let (now, asked) = (Rc::new(Cell::new(Instant::now())), Rc::new(Cell::new(0)));
        let uid = Rc::new(Cell::new(rustix::process::getuid().as_raw()));
        let (kbd, pad) = (Fake::new("Keyboard", &[CTRL, C], &[]), Fake::touchpad("Touchpad"));
        let new = Rc::new(RefCell::new(vec![(("1".into(), 1), kbd.clone()), (("2".into(), 2), pad.clone())]));
        let folder = super::folder(name);
        let server = UnixListener::bind(folder.join("input.sock")).unwrap();
        let (found, screen, asking, clock) = (new.clone(), uid.clone(), asked.clone(), now.clone());
        let world = World {
            find: Box::new(move |_| found.take()),
            user: Box::new(move || {
                asking.set(asking.get() + 1);
                Some(screen.get())
            }),
            clock: Box::new(move || clock.get()),
        };
        let service = Service::new(server, folder.clone(), world).unwrap();
        let app = UnixStream::connect(folder.join("input.sock")).unwrap();
        let mut rig = Self { now, uid, asked, new, kbd, pad, folder, service, app };
        rig.app = rig.connect("{\"key\": \"KEY_RIGHTCTRL\"}");
        rig
    }

    fn connect(&mut self, hello: &str) -> UnixStream {
        let mut app = UnixStream::connect(self.folder.join("input.sock")).unwrap();
        app.set_nonblocking(true).unwrap();
        app.write_all(format!("{hello}\n").as_bytes()).unwrap();
        self.run(0);
        app
    }

    fn run(&mut self, millis: u64) {
        self.now.set(self.now.get() + Duration::from_millis(millis));
        for _ in 0..4 {
            self.service.step(Duration::ZERO).unwrap();
        }
    }

    fn key(&mut self, code: u16, value: i32) {
        self.kbd.push(&[(EV_KEY, code, value), SYN]);
        self.run(0);
    }

    fn hold(&mut self) {
        self.key(CTRL, 1);
        self.run(200);
    }

    fn touch(&mut self, x: i32, y: i32) {
        self.pad.push(&[(EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y), (EV_KEY, BTN_TOUCH, 1), SYN]);
        self.run(0);
    }

    fn lift(&mut self) {
        self.pad.push(&[(EV_KEY, BTN_TOUCH, 0), SYN]);
        self.run(0);
    }

    fn got(&mut self) -> Value {
        let mut data = [0; 65536];
        let count = self.app.read(&mut data).unwrap_or(0);
        serde_json::Deserializer::from_slice(&data[..count]).into_iter::<Value>().map(Result::unwrap).collect()
    }
}

fn last(got: &Value) -> &Value {
    got.as_array().unwrap().last().unwrap()
}

#[test]
fn hold_touch_release() {
    let mut rig = Rig::new("hold");
    rig.hold();
    assert!(rig.pad.grabbed());
    rig.touch(500, 250);
    rig.touch(600, 250);
    rig.lift();
    rig.key(CTRL, 0);
    assert_eq!(rig.got(), json!([["start", 100.0, 50.0], ["down", 0.5, 0.5], ["move", 0.6, 0.5], ["up"], ["end"]]));
    assert!(!rig.pad.grabbed());
}

#[test]
fn normal_shortcut_never_takes_the_touchpad() {
    let mut rig = Rig::new("shortcut");
    rig.key(CTRL, 1);
    rig.key(C, 1);
    rig.run(1000);
    assert_eq!(rig.got(), json!([]), "the app doesn't even learn it happened");
    assert!(!rig.pad.grabbed());
}

#[test]
fn slow_shortcut_gives_the_touchpad_back() {
    let mut rig = Rig::new("slow");
    rig.hold();
    rig.key(C, 1);
    assert_eq!(rig.got(), json!([["start", 100.0, 50.0], ["cancel"], ["end"]]));
    assert!(!rig.pad.grabbed());
}

#[test]
fn other_keys_are_never_sent_or_looked_into() {
    let mut rig = Rig::new("others");
    let before = rig.asked.get();
    for _ in 0..3 {
        rig.key(C, 1);
        rig.key(C, 0);
    }
    assert_eq!(rig.got(), json!([]));
    assert_eq!(rig.asked.get(), before);
}

#[test]
fn waits_for_a_resting_finger_before_taking_the_touchpad() {
    let mut rig = Rig::new("resting");
    rig.touch(100, 100);
    rig.hold();
    assert!(!rig.pad.grabbed() && rig.got() == json!([]));
    rig.lift();
    assert!(rig.pad.grabbed() && rig.got() == json!([["start", 100.0, 50.0]]));
}

#[test]
fn waits_for_the_lift_before_giving_it_back() {
    let mut rig = Rig::new("lift");
    rig.hold();
    rig.touch(100, 100);
    rig.key(CTRL, 0);
    assert!(rig.pad.grabbed() && *last(&rig.got()) == json!(["end"]));
    rig.lift();
    assert!(!rig.pad.grabbed() && rig.got() == json!([]));
}

#[test]
fn second_finger_does_not_make_the_position_jump() {
    let mut rig = Rig::new("second");
    rig.hold();
    rig.touch(100, 100);
    rig.pad.push(&[(EV_KEY, TWO, 1), SYN]);
    rig.run(0);
    rig.pad.push(&[(EV_KEY, TWO, 0), (EV_ABS, ABS_X, 900), SYN]);
    rig.run(0);
    rig.touch(950, 100);
    assert_eq!(*last(&rig.got()), json!(["cancel"]));
    rig.lift();
    rig.touch(200, 100);
    assert_eq!(rig.got(), json!([["down", 0.2, 0.2]]));
}

#[test]
fn lost_key_up_does_not_lock_the_touchpad() {
    let mut rig = Rig::new("lost");
    rig.hold();
    rig.kbd.state.borrow_mut().held.clear();
    rig.run(1000);
    assert!(!rig.pad.grabbed());
}

#[test]
fn app_dying_gives_the_touchpad_back() {
    let mut rig = Rig::new("dying");
    rig.hold();
    rig.app.shutdown(std::net::Shutdown::Both).unwrap();
    rig.run(0);
    assert!(!rig.pad.grabbed() && rig.service.state == State::Idle);
}

#[test]
fn app_dying_while_the_finger_moves() {
    let mut rig = Rig::new("moving");
    rig.hold();
    rig.app.shutdown(std::net::Shutdown::Both).unwrap();
    rig.touch(300, 300);
    rig.lift();
    assert!(!rig.pad.grabbed() && rig.service.state == State::Idle);
}

#[test]
fn keyboard_unplugged_while_held() {
    let mut rig = Rig::new("keyboard");
    rig.hold();
    rig.kbd.unplug();
    rig.run(0);
    assert!(!rig.pad.grabbed() && rig.service.devices() == (0, true, 1));
}

#[test]
fn touchpad_unplugged_and_another_plugged_in() {
    let mut rig = Rig::new("replug");
    let note = |rig: &Rig| std::fs::read_to_string(rig.folder.join("touchpad")).unwrap();
    assert_eq!(note(&rig), "Touchpad");
    rig.hold();
    rig.pad.unplug();
    rig.run(0);
    assert!(*last(&rig.got()) == json!(["end"]) && !rig.service.devices().1);
    assert_eq!(note(&rig), "");
    rig.key(CTRL, 0);
    let fresh = Fake::touchpad("Touchpad 2");
    rig.new.borrow_mut().push((("3".into(), 3), fresh.clone()));
    rig.run(SCAN.as_millis() as u64);
    rig.hold();
    assert!(fresh.grabbed() && note(&rig) == "Touchpad 2");
}

#[test]
fn other_users_cannot_connect() {
    let mut rig = Rig::new("users");
    rig.uid.set(4242);
    let mut other = rig.connect("{\"key\": \"KEY_RIGHTCTRL\"}");
    assert!(!matches!(other.read(&mut [0; 100]), Ok(1..)));
    assert_eq!(rig.service.devices().2, 1);
}

#[test]
fn only_the_person_at_the_screen_gets_events() {
    let mut rig = Rig::new("screen");
    rig.uid.set(4242);
    rig.hold();
    assert!(rig.got() == json!([]) && !rig.pad.grabbed());
}

#[test]
fn apps_cannot_watch_other_keys() {
    let long = format!("\"{}\"", "x".repeat(400));
    for (i, hello) in ["{\"key\": \"KEY_A\"}", "{\"key\": null}", "{}", "[]", "\u{fffd}", "", &long].into_iter().enumerate() {
        let mut rig = Rig::new(&format!("hello-{i}"));
        let mut app = rig.connect(hello);
        rig.hold();
        assert!(matches!(app.read(&mut [0; 100]), Ok(0) | Err(_)), "{hello}");
        assert!(rig.service.devices().2 == 0 && !rig.pad.grabbed(), "{hello}");
    }
}

#[test]
fn a_new_app_replaces_the_old_one() {
    let mut rig = Rig::new("replace");
    rig.hold();
    rig.app = rig.connect("{\"key\": \"KEY_RIGHTCTRL\"}");
    assert!(!rig.pad.grabbed() && rig.service.devices().2 == 1);
    rig.key(CTRL, 0);
    rig.hold();
    assert_eq!(rig.got(), json!([["start", 100.0, 50.0]]));
}

/// The old app's goodbye arrives together with the new app, which hasn't said anything yet.
#[test]
fn a_new_app_is_not_mistaken_for_the_old_one() {
    let mut rig = Rig::new("mistaken");
    rig.app = UnixStream::connect(rig.folder.join("input.sock")).unwrap();
    rig.app.set_nonblocking(true).unwrap();
    rig.run(0);
    rig.app.write_all(b"{\"key\": \"KEY_RIGHTCTRL\"}\n").unwrap();
    rig.run(0);
    rig.hold();
    assert_eq!(rig.got(), json!([["start", 100.0, 50.0]]));
}

#[test]
fn touchscreens_and_tablets_are_not_touchpads() {
    assert!(is_touchpad(&[BTN_TOUCH, FINGER], &[0]));
    assert!(!is_touchpad(&[BTN_TOUCH, FINGER], &[1]));
    assert!(!is_touchpad(&[BTN_TOUCH, FINGER, PEN], &[0]));
}
