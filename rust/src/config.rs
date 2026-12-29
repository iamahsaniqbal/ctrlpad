// SPDX-License-Identifier: GPL-3.0-or-later
//! Settings: ~/.config/ctrlpad/config.json, plus the names of every action.
use crate::pad::{POINTS, Point, normalise};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::io::{self, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::{env, f64::consts::TAU, fs};

/// Made by the input service.
pub const RUN_DIR: &str = "/run/ctrlpad";
pub const MAX_BUTTONS: usize = 6;
pub const MAX_NAME: usize = 24;

/// The keys that can be held: name, label, and the kernel's code.
pub const KEYS: [(&str, &str, u16); 5] = [
    ("KEY_RIGHTCTRL", "Right Ctrl", 97),
    ("KEY_RIGHTALT", "Right Alt", 100),
    ("KEY_COMPOSE", "Menu", 127),
    ("KEY_LEFTCTRL", "Left Ctrl", 29),
    ("KEY_LEFTALT", "Left Alt", 56),
];

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EdgeAction {
    Volume,
    Brightness,
    Seek,
    Off,
}

impl EdgeAction {
    pub const ALL: [Self; 4] = [Self::Volume, Self::Brightness, Self::Seek, Self::Off];

    pub fn label(self) -> &'static str {
        match self {
            Self::Volume => "Volume",
            Self::Brightness => "Brightness",
            Self::Seek => "Skip through media",
            Self::Off => "Off",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Action {
    PlayPause,
    Next,
    Previous,
    Mute,
    Screenshot,
    ShowDesktop,
    Overview,
    Command,
}

impl Action {
    pub const ALL: [Self; 8] =
        [Self::PlayPause, Self::Next, Self::Previous, Self::Mute, Self::Screenshot, Self::ShowDesktop, Self::Overview, Self::Command];

    pub fn label(self) -> &'static str {
        match self {
            Self::PlayPause => "Play / pause",
            Self::Next => "Next track",
            Self::Previous => "Previous track",
            Self::Mute => "Mute",
            Self::Screenshot => "Screenshot",
            Self::ShowDesktop => "Show desktop",
            Self::Overview => "Window overview",
            Self::Command => "Run a command",
        }
    }

    fn works(self, kde: bool) -> bool {
        kde || !matches!(self, Self::ShowDesktop | Self::Overview)
    }

    /// What can be picked in the settings: what works here, and what is already picked.
    pub fn choices(current: Self) -> Vec<Self> {
        Self::ALL.into_iter().filter(|&action| action.works(on_kde()) || action == current).collect()
    }
}

fn on_kde() -> bool {
    env::var("XDG_CURRENT_DESKTOP").is_ok_and(|names| names.split(':').any(|name| name == "KDE"))
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Side {
    Left,
    Right,
    Bottom,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Edges {
    pub left: EdgeAction,
    pub right: EdgeAction,
    pub bottom: EdgeAction,
}

impl Edges {
    pub fn get(&self, side: Side) -> EdgeAction {
        match side {
            Side::Left => self.left,
            Side::Right => self.right,
            Side::Bottom => self.bottom,
        }
    }
}

/// A button or a shape.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Item {
    pub name: String,
    #[serde(rename = "do")]
    pub action: Action,
    pub command: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub points: Option<Vec<Point>>,
}

impl Item {
    pub fn new(action: Action) -> Self {
        Self { name: action.label().into(), action, command: String::new(), points: None }
    }

    fn clean(raw: &Value) -> Option<Self> {
        let action: Action = parse(raw.get("do"))?;
        let name = Some(text(raw.get("name"))).filter(|name| !name.is_empty());
        let points = parse::<Vec<Point>>(raw.get("points")).filter(|points| points.len() == POINTS);
        let name = name.unwrap_or_else(|| action.label().into());
        Some(Self { name, action, command: text(raw.get("command")), points })
    }
}

fn parse<T: serde::de::DeserializeOwned>(raw: Option<&Value>) -> Option<T> {
    serde_json::from_value(raw?.clone()).ok()
}

/// The Python version may have cut a name in the middle of an emoji. Such a half makes serde_json refuse the whole file.
fn whole_letters(json: &str) -> String {
    let (mut out, mut rest) = (String::with_capacity(json.len()), json);
    while let Some(at) = rest.find('\\') {
        let (before, escape) = rest.split_at(at);
        out.push_str(before);
        let half = |from: usize| u16::from_str_radix(escape.get(from..from + 6)?.strip_prefix("\\u")?, 16).ok();
        let (length, text) = match (half(0), half(6)) {
            (Some(0xd800..=0xdbff), Some(0xdc00..=0xdfff)) => (12, &escape[..12]),
            (Some(0xd800..=0xdfff), _) => (6, "\u{fffd}"),
            _ => {
                let length = 1 + escape.chars().nth(1).map_or(0, char::len_utf8);
                (length, &escape[..length])
            }
        };
        out.push_str(text);
        rest = &escape[length..];
    }
    out + rest
}

/// Someone may write a name like 5 without quotes.
fn text(raw: Option<&Value>) -> String {
    match raw {
        Some(Value::String(text)) => text.clone(),
        Some(Value::Number(number)) if number.as_f64() != Some(0.0) => number.to_string(),
        _ => String::new(),
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Config {
    pub key: String,
    pub map: bool,
    pub edges: Edges,
    pub buttons: Vec<Item>,
    pub shapes: Vec<Item>,
}

impl Default for Config {
    fn default() -> Self {
        Self::usual(on_kde())
    }
}

impl Config {
    pub fn usual(kde: bool) -> Self {
        let buttons = [Action::Screenshot, Action::ShowDesktop, Action::PlayPause, Action::Mute];
        let circle: Vec<Point> = (0..=40).map(|i| f64::from(i) * TAU / 40.0).map(|turn| (turn.cos(), turn.sin())).collect();
        let shape = |action, name: &str, path: &[Point]| Item { name: name.into(), points: Some(normalise(path)), ..Item::new(action) };
        let round = if Action::Overview.works(kde) { Action::Overview } else { Action::PlayPause };
        Self {
            key: KEYS[0].0.into(),
            map: true,
            edges: Edges { left: EdgeAction::Brightness, right: EdgeAction::Volume, bottom: EdgeAction::Seek },
            buttons: buttons.into_iter().filter(|action| action.works(kde)).map(Item::new).collect(),
            shapes: vec![shape(round, "Circle", &circle), shape(Action::Screenshot, "Tick", &[(0.0, 0.55), (0.35, 0.9), (1.0, 0.0)])],
        }
    }

    /// A complete, valid config from whatever was in the file. Bad parts fall back or drop out.
    pub fn clean(raw: &Value) -> Self {
        let mut cfg = Self::default();
        if let Some(key) = raw["key"].as_str().filter(|key| KEYS.iter().any(|known| known.0 == *key)) {
            cfg.key = key.into();
        }
        cfg.map = raw["map"].as_bool().unwrap_or(cfg.map);
        let edge = |name: &str, default| parse(raw["edges"].get(name)).unwrap_or(default);
        cfg.edges =
            Edges { left: edge("left", cfg.edges.left), right: edge("right", cfg.edges.right), bottom: edge("bottom", cfg.edges.bottom) };
        if let Some(items) = raw["buttons"].as_array() {
            cfg.buttons = items.iter().filter_map(Item::clean).take(MAX_BUTTONS).collect();
        }
        if let Some(items) = raw["shapes"].as_array() {
            cfg.shapes = items.iter().filter_map(Item::clean).filter(|item| item.points.is_some()).collect();
        }
        cfg
    }

    /// Fails if the file exists but isn't a readable JSON object.
    pub fn load(path: &Path) -> io::Result<Self> {
        let raw = match fs::read_to_string(path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Self::default()),
            other => other?,
        };
        match serde_json::from_str(&whole_letters(raw.trim_start_matches('\u{feff}')))? {
            raw @ Value::Object(_) => Ok(Self::clean(&raw)),
            _ => Err(io::Error::other("config is not a JSON object")),
        }
    }

    pub fn save(&self, target: &Path) -> io::Result<()> {
        fs::create_dir_all(target.with_file_name(""))?;
        let tmp = target.with_extension("tmp");
        // It holds commands we run, so nobody else gets to edit it.
        let mut file = fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(&tmp)?;
        let mut text = Vec::new();
        let pretty = serde_json::ser::PrettyFormatter::with_indent(b" ");
        self.serialize(&mut serde_json::Serializer::with_formatter(&mut text, pretty))?;
        file.write_all(&text)?;
        fs::rename(tmp, target)
    }
}

pub fn path() -> PathBuf {
    let base = env::var_os("XDG_CONFIG_HOME").filter(|dir| !dir.is_empty()).map(PathBuf::from);
    base.unwrap_or_else(|| home().join(".config")).join("ctrlpad/config.json")
}

pub fn home() -> PathBuf {
    env::home_dir().unwrap_or_else(|| "/".into())
}
