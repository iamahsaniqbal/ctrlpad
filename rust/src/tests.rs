// SPDX-License-Identifier: GPL-3.0-or-later
//! Everything but the devices, the screen and the desktop.
//!
//! The files in tests/recorded/ hold what the Python version did with made-up input. This one must
//! do the same. tests/record.py makes them.
use crate::agent::Agent;
use crate::config::{Action, Config, EdgeAction, Edges, Item, MAX_BUTTONS, Side};
use crate::levels::{Levels, Order};
use crate::pad::{Done, Pad, Point, TOP, Zone, find, normalise};
use crate::system::{Computer, find_backlight};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::f64::consts::TAU;
use std::fs;
use std::path::PathBuf;
use std::rc::Rc;
use std::time::{Duration, Instant};

mod input;

/// A new empty folder.
pub fn folder(name: &str) -> PathBuf {
    let folder = std::env::temp_dir().join(format!("ctrlpad-test-{}-{name}", std::process::id()));
    let _ = fs::remove_dir_all(&folder);
    fs::create_dir_all(&folder).unwrap();
    folder
}

fn recorded(name: &str) -> Vec<Value> {
    let text = fs::read_to_string(format!("{}/tests/recorded/{name}.jsonl", env!("CARGO_MANIFEST_DIR"))).unwrap();
    text.lines().map(|line| serde_json::from_str(line).unwrap()).collect()
}

/// The same, but for the last digits of a fraction: Python adds up in a slightly different way.
fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(a), Value::Number(b)) => (a.as_f64().unwrap() - b.as_f64().unwrap()).abs() < 1e-9,
        (Value::Array(a), Value::Array(b)) => a.len() == b.len() && a.iter().zip(b).all(|(a, b)| same(a, b)),
        (Value::Object(a), Value::Object(b)) => a.len() == b.len() && a.iter().all(|(key, a)| b.get(key).is_some_and(|b| same(a, b))),
        _ => a == b,
    }
}

fn points(raw: &Value) -> Vec<Point> {
    serde_json::from_value(raw.clone()).unwrap()
}

/// Settings from the edges and buttons of a recorded case.
fn settings(raw: &Value) -> Config {
    Config { shapes: Vec::new(), ..Config::clean(raw) }
}

#[test]
fn shapes_as_recorded() {
    let mut cases = recorded("shapes").into_iter();
    let known: Vec<Vec<Point>> = cases.next().unwrap().as_array().unwrap().iter().map(points).collect();
    for case in cases {
        let path = points(&case[0]);
        assert!(same(&json!(normalise(&path)), &case[1]), "{path:?}");
        let options = case[2].as_array().unwrap().iter().map(|i| known[i.as_u64().unwrap() as usize].as_slice());
        assert_eq!(json!(find(&path, options)), case[3], "{path:?}");
    }
}

fn side(edge: Side) -> &'static str {
    match edge {
        Side::Left => "left",
        Side::Right => "right",
        Side::Bottom => "bottom",
    }
}

#[test]
fn touches_as_recorded() {
    for case in recorded("touches") {
        let cfg = settings(&case[0]);
        let mut pad = Pad::new(case[1].as_f64().unwrap(), case[2].as_f64().unwrap());
        for step in case[3].as_array().unwrap() {
            let at = (step[1].as_f64().unwrap(), step[2].as_f64().unwrap());
            let result = match step[0].as_str().unwrap() {
                "down" => {
                    pad.down(&cfg, at);
                    Value::Null
                }
                "move" => json!(pad.moved(at).map(|(edge, change)| json!(["slide", side(edge), change]))),
                "clear" => {
                    pad.clear();
                    Value::Null
                }
                _ => match pad.up(&cfg) {
                    None => Value::Null,
                    Some(Done::Tap { edge, forward }) => json!(["tap", side(edge), forward]),
                    Some(Done::Button(i)) => json!(["button", i]),
                    Some(Done::Shape(path)) => json!(["shape", path]),
                },
            };
            let zone = pad.zone.map(|zone| match zone {
                Zone::Top => "top",
                Zone::Middle => "middle",
                Zone::Edge(edge) => side(edge),
            });
            let ours = json!([result, zone, pad.button(&cfg)]);
            assert!(same(&ours, &json!([step[3], step[4], step[5]])), "{step} became {ours}");
        }
    }
}

#[test]
fn files_as_recorded() {
    for case in recorded("files") {
        let mut cfg = Config::usual(true);
        let clean = Config::clean(&case[0]);
        // The defaults depend on the desktop, and the recording was made on KDE.
        if clean.buttons != Config::default().buttons || case[0]["buttons"].is_array() {
            cfg.buttons = clean.buttons;
        }
        if clean.shapes != Config::default().shapes || case[0]["shapes"].is_array() {
            cfg.shapes = clean.shapes;
        }
        let ours = json!(Config { key: clean.key, map: clean.map, edges: clean.edges, ..cfg });
        assert!(same(&ours, &case[1]), "{}\nbecame {ours}\nnot    {}", case[0], case[1]);
    }
}

fn edge_action(name: &Value) -> EdgeAction {
    serde_json::from_value(name.clone()).unwrap()
}

#[test]
fn slides_as_recorded() {
    for case in recorded("slides") {
        let mut levels = Levels::default();
        (levels.volume, levels.brightness) = (case[0]["volume"].as_f64(), case[0]["brightness"].as_f64());
        (levels.sent_volume, levels.sent_brightness) = (levels.volume, levels.brightness);
        levels.muted = case[1] == true;
        for step in case[2].as_array().unwrap() {
            let sent: Vec<Order> = match step[0].as_str().unwrap() {
                "slide" => levels.slide(edge_action(&step[1]), step[2].as_f64().unwrap()).into_iter().collect(),
                "skip" => {
                    levels.skip(step[1] == true);
                    levels.flush(true)
                }
                _ => levels.flush(step[1] == true),
            };
            let sent = sent.into_iter().map(|order| match order {
                Order::Seek(micro) => json!(["seek", micro]),
                Order::Brightness(level) => json!(["brightness", level]),
                Order::Volume(level) => json!(["volume", level]),
                Order::Unmute => json!(["unmute"]),
            });
            let ours = json!([Value::from_iter(sent), levels.volume, levels.brightness, levels.skipped, levels.muted]);
            assert!(same(&ours, &json!([step[3], step[4], step[5], step[6], step[7]])), "{step} became {ours}");
        }
    }
}

#[test]
fn captions_as_recorded() {
    for case in recorded("captions") {
        let mut cfg = settings(&case[0]);
        if case[0]["shapes"] == true {
            cfg.shapes = Config::default().shapes;
        }
        let mut agent = Agent::new(cfg, Fake::default());
        agent.pad = Pad::new(100.0, 60.0);
        agent.note = case[2].as_str().unwrap().into();
        (agent.levels.volume, agent.levels.brightness) = (case[3].as_f64(), case[4].as_f64());
        agent.levels.skipped = case[5].as_f64().unwrap();
        for (i, at) in points(&case[1]).into_iter().enumerate() {
            if i == 0 { agent.pad.down(&agent.cfg, at) } else { _ = agent.pad.moved(at) }
        }
        assert_eq!(json!(agent.caption()), case[6], "{case}");
    }
}

// The pad

const PAD: (f64, f64) = (100.0, 60.0);

fn drag(cfg: &Config, points: &[Point]) -> (Pad, Vec<(Side, f64)>) {
    let mut pad = Pad::new(PAD.0, PAD.1);
    pad.down(cfg, points[0]);
    let moves = points[1..].iter().filter_map(|&at| pad.moved(at)).collect();
    (pad, moves)
}

#[test]
fn right_edge_slides_up_to_raise() {
    let cfg = Config::usual(true);
    let (mut pad, moves) = drag(&cfg, &[(0.95, 0.9), (0.95, 0.8), (0.95, 0.7), (0.95, 0.6)]);
    assert!(!moves.is_empty() && moves.iter().all(|&(edge, change)| edge == Side::Right && change > 0.0));
    assert_eq!(pad.up(&cfg), None);
}

#[test]
fn full_slide_covers_the_whole_range() {
    let steps: Vec<Point> = (0..=100).map(|i| (0.05, 1.0 - f64::from(i) * (1.0 - TOP) / 100.0)).collect();
    let (_, moves) = drag(&Config::usual(true), &steps);
    assert!((moves.iter().map(|step| step.1).sum::<f64>() - 1.0).abs() < 0.08);
}

#[test]
fn small_wobble_is_a_tap_not_a_slide() {
    let cfg = Config::usual(true);
    let (mut pad, moves) = drag(&cfg, &[(0.8, 0.95), (0.81, 0.95)]);
    assert!(moves.is_empty());
    assert_eq!(pad.up(&cfg), Some(Done::Tap { edge: Side::Bottom, forward: true }));
}

#[test]
fn button_is_the_one_under_the_finger_when_lifted() {
    let cfg = Config::usual(true);
    assert_eq!(drag(&cfg, &[(0.1, 0.1), (0.6, 0.1)]).0.up(&cfg), Some(Done::Button(2)));
    assert_eq!(drag(&cfg, &[(0.1, 0.1), (0.1, 0.6)]).0.up(&cfg), None, "sliding off the row cancels");
}

#[test]
fn edge_turned_off_is_part_of_the_middle() {
    let mut cfg = Config::usual(true);
    cfg.edges.left = EdgeAction::Off;
    assert_eq!(drag(&cfg, &[(0.05, 0.5)]).0.zone, Some(Zone::Middle));
}

#[test]
fn nothing_comes_of_a_tiny_stroke_or_no_touch() {
    let cfg = Config::usual(true);
    assert_eq!(drag(&cfg, &[(0.5, 0.5), (0.52, 0.5)]).0.up(&cfg), None);
    let mut pad = Pad::new(PAD.0, PAD.1);
    assert_eq!(pad.moved((0.5, 0.5)), None);
    assert_eq!(pad.up(&cfg), None);
}

#[test]
fn circle_matches_from_any_start_in_any_direction() {
    let shapes = Config::usual(true).shapes;
    for (start, way) in [(0.0, 1.0), (2.0, -1.0), (4.0, 1.0)] {
        let turn = |i: i32| start + way * f64::from(i) / 5.0;
        let path: Vec<Point> = (0..32).map(|i| (50.0 + 12.0 * turn(i).cos(), 30.0 + 14.0 * turn(i).sin())).collect();
        let found = find(&path, shapes.iter().filter_map(|shape| shape.points.as_deref()));
        assert_eq!(found.map(|i| shapes[i].name.as_str()), Some("Circle"));
    }
}

// Settings

/// The Python version cuts a long name in the middle of an emoji, and reads that back without trouble.
#[test]
fn half_an_emoji_does_not_lose_the_settings() {
    let path = folder("emoji").join("config.json");
    let read = |name: &str| {
        fs::write(&path, format!(r#"{{"key": "KEY_LEFTALT", "buttons": [{{"name": "{name}", "do": "mute"}}]}}"#)).unwrap();
        let cfg = Config::load(&path).unwrap();
        assert_eq!(cfg.key, "KEY_LEFTALT");
        cfg.buttons[0].name.clone()
    };
    assert_eq!(read(r"Party \ud83c"), "Party \u{fffd}");
    assert_eq!(read(r"\udf89 \ud83c\ud83c\udf89"), "\u{fffd} \u{fffd}\u{1f389}");
    assert_eq!(read(r"\\ud83c \ud83c"), "\\ud83c \u{fffd}");
}

#[test]
fn only_what_works_on_the_desktop_is_used() {
    let has_kde_only = |cfg: Config| {
        let mut all = cfg.buttons.into_iter().chain(cfg.shapes);
        all.any(|item| matches!(item.action, Action::ShowDesktop | Action::Overview))
    };
    assert!(has_kde_only(Config::usual(true)));
    assert!(!has_kde_only(Config::usual(false)));
}

#[test]
fn settings_survive_a_round_trip() {
    use std::os::unix::fs::PermissionsExt;
    let path = folder("round-trip").join("new/config.json");
    assert_eq!(Config::load(&path).unwrap(), Config::default(), "no file yet");
    let mut cfg = Config::usual(true);
    cfg.key = "KEY_LEFTALT".into();
    cfg.buttons.push(Item { name: "آواز 🎵".into(), command: "echo \"hi\"".into(), ..Item::new(Action::Command) });
    cfg.save(&path).unwrap();
    assert_eq!(Config::load(&path).unwrap(), cfg);
    assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o077, 0, "it holds commands we run");
}

#[test]
fn unreadable_settings_are_an_error_and_odd_ones_are_not() {
    let path = folder("broken").join("config.json");
    for broken in ["{oops", "", "[]", "7"] {
        fs::write(&path, broken).unwrap();
        assert!(Config::load(&path).is_err(), "{broken}");
    }
    fs::write(&path, "\u{feff}{\"key\": [], \"map\": false}").unwrap();
    let cfg = Config::load(&path).unwrap();
    assert!(cfg.key == "KEY_RIGHTCTRL" && !cfg.map);
}

#[test]
fn no_more_buttons_than_fit() {
    let cfg = Config::clean(&json!({ "buttons": vec![json!({ "do": "next" }); 9] }));
    assert_eq!(cfg.buttons.len(), MAX_BUTTONS);
}

// The background app

/// Writes down what the computer would have done.
#[derive(Default)]
struct Fake {
    done: Rc<RefCell<Vec<String>>>,
    locked: bool,
}

impl Computer for Fake {
    fn refresh(&mut self, levels: &mut Levels) {
        (levels.volume, levels.brightness) = (Some(0.5), Some(0.5));
        (levels.sent_volume, levels.sent_brightness) = (levels.volume, levels.brightness);
    }

    fn idle(&self) -> bool {
        true
    }

    fn send(&mut self, order: Order) {
        self.done.borrow_mut().push(format!("{order:?}"));
    }

    fn run(&mut self, item: &Item) -> bool {
        if !self.locked {
            self.done.borrow_mut().push(item.name.clone());
        }
        !self.locked
    }
}

/// With the key held, and everything it does.
fn held(locked: bool) -> (Agent<Fake>, Rc<RefCell<Vec<String>>>) {
    let done = Rc::new(RefCell::new(Vec::new()));
    let mut agent = Agent::new(Config::usual(true), Fake { done: done.clone(), locked });
    agent.receive(&json!(["start", 100.0, 60.0]));
    (agent, done)
}

fn say(agent: &mut Agent<Fake>, messages: Value) {
    for message in messages.as_array().unwrap() {
        agent.receive(message);
    }
}

#[test]
fn screenshot_waits_until_the_map_is_gone() {
    let (mut agent, done) = held(false);
    say(&mut agent, json!([["down", 0.1, 0.1], ["up"]]));
    assert!(agent.caption().starts_with("Let go"));
    agent.receive(&json!(["end"]));
    assert!(!agent.holding);
    agent.tick(Instant::now());
    assert!(done.borrow().is_empty(), "too early");
    agent.tick(Instant::now() + Duration::from_millis(250));
    agent.tick(Instant::now() + Duration::from_millis(500));
    assert_eq!(*done.borrow(), ["Screenshot"]);
}

#[test]
fn letting_go_of_the_key_finishes_the_touch() {
    let (mut agent, done) = held(false);
    say(&mut agent, json!([["down", 0.6, 0.1], ["end"]]));
    assert_eq!(*done.borrow(), ["Play / pause"]);
}

#[test]
fn cancel_presses_nothing() {
    let (mut agent, done) = held(false);
    say(&mut agent, json!([["down", 0.6, 0.1], ["cancel"], ["end"]]));
    agent.tick(Instant::now() + Duration::from_secs(1));
    assert!(done.borrow().is_empty());
}

#[test]
fn locked_screen_runs_nothing() {
    let (mut agent, done) = held(true);
    say(&mut agent, json!([["down", 0.6, 0.1], ["up"]]));
    assert!(done.borrow().is_empty());
    assert_eq!(agent.caption(), "Play / pause: not available");
}

#[test]
fn a_slide_is_sent_a_moment_later_and_only_once() {
    let (mut agent, done) = held(false);
    say(&mut agent, json!([["down", 0.05, 0.9], ["move", 0.05, 0.8], ["move", 0.05, 0.7], ["move", 0.05, 0.61]]));
    assert!(done.borrow().is_empty());
    agent.tick(Instant::now() + Duration::from_millis(40));
    agent.tick(Instant::now() + Duration::from_millis(80));
    assert_eq!(done.borrow().len(), 1);
    assert!(done.borrow()[0].starts_with("Brightness(0.7"), "{}", done.borrow()[0]);
}

#[test]
fn a_tap_skips_ten_seconds() {
    let (mut agent, done) = held(false);
    say(&mut agent, json!([["down", 0.7, 0.95], ["up"]]));
    assert_eq!((done.borrow()[0].as_str(), agent.caption().as_str()), ("Seek(10000000)", "+10 s"));
}

#[test]
fn a_drawn_circle_runs_its_action() {
    let (mut agent, done) = held(false);
    let turn = |i: i32| f64::from(i) * TAU / 30.0;
    for i in 0..=30 {
        let kind = if i == 0 { "down" } else { "move" };
        agent.receive(&json!([kind, 0.5 + 0.2 * turn(i).cos(), 0.55 + 0.2 * turn(i).sin()]));
    }
    agent.receive(&json!(["up"]));
    assert_eq!((done.borrow()[0].as_str(), agent.caption().as_str()), ("Circle", "Circle"));
    say(&mut agent, json!([["down", 0.3, 0.5], ["move", 0.7, 0.5], ["up"]]));
    assert_eq!(agent.caption(), "No matching shape");
}

#[test]
fn settings_that_change_during_a_touch_do_no_harm() {
    let (mut agent, done) = held(false);
    say(&mut agent, json!([["down", 0.95, 0.9], ["move", 0.95, 0.7]]));
    agent.cfg.edges = Edges { left: EdgeAction::Off, right: EdgeAction::Off, bottom: EdgeAction::Off };
    say(&mut agent, json!([["move", 0.95, 0.5], ["up"], ["down", 0.9, 0.1]]));
    agent.cfg.buttons.clear();
    assert_eq!(agent.caption(), "");
    say(&mut agent, json!([["up"], ["end"], ["nonsense"], [], 7, ["down", "x"]]));
    agent.tick(Instant::now() + Duration::from_secs(1));
    assert!(done.borrow().is_empty());
}

#[test]
fn prefers_the_backlight_the_kernel_prefers() {
    let root = folder("backlight");
    assert_eq!(find_backlight(&root), None);
    for (name, kind) in [("a-raw", "raw"), ("b-firmware", "firmware"), ("c-platform", "platform")] {
        fs::create_dir(root.join(name)).unwrap();
        fs::write(root.join(name).join("type"), format!("{kind}\n")).unwrap();
    }
    assert_eq!(find_backlight(&root), Some(root.join("b-firmware")));
}
