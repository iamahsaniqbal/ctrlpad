// SPDX-License-Identifier: GPL-3.0-or-later
//! What the on-screen map and the settings window have in common.
slint::include_modules!();

use crate::config::{Action, Config, EdgeAction, Side};
use crate::pad::Point;
use slint::{ModelRc, SharedString, VecModel};
use std::fmt::Write;
use std::process::Command;

fn symbol(action: Action) -> Symbol {
    match action {
        Action::PlayPause => Symbol::Play,
        Action::Next => Symbol::Next,
        Action::Previous => Symbol::Previous,
        Action::Mute => Symbol::Muted,
        Action::Screenshot => Symbol::Camera,
        Action::ShowDesktop => Symbol::Desktop,
        Action::Overview => Symbol::Grid,
        Action::Command => Symbol::Terminal,
    }
}

pub fn buttons(cfg: &Config) -> ModelRc<PadButton> {
    let button = |item: &crate::config::Item| PadButton { name: item.name.as_str().into(), symbol: symbol(item.action) };
    ModelRc::new(VecModel::from_iter(cfg.buttons.iter().map(button)))
}

pub fn edge(cfg: &Config, side: Side, level: impl Fn(EdgeAction) -> Option<f64>, touched: bool) -> PadEdge {
    let action = cfg.edges.get(side);
    PadEdge {
        on: action != EdgeAction::Off,
        seek: action == EdgeAction::Seek,
        symbol: if action == EdgeAction::Brightness { Symbol::Brightness } else { Symbol::Volume },
        level: level(action).unwrap_or(-1.0) as f32,
        touched,
    }
}

/// The desktop's font. Slint would pick another one: it leaves out what fontconfig adds to every search.
pub fn font() -> SharedString {
    let found = Command::new("fc-match").args(["-f", "%{family[0]}", "sans-serif"]).output();
    found.map(|found| String::from_utf8_lossy(&found.stdout).trim().into()).unwrap_or_default()
}

/// A line through these points, as Slint's `Path` wants it.
pub fn path(points: impl Iterator<Item = Point>) -> String {
    let mut text = String::new();
    for (x, y) in points {
        let step = if text.is_empty() { 'M' } else { 'L' };
        let _ = write!(text, "{step}{x:.1} {y:.1} "); // writing to a String can't fail
    }
    text
}
