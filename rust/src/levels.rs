// SPDX-License-Identifier: GPL-3.0-or-later
//! Volume, brightness and skipping: works out what to send, and when.
use crate::config::EdgeAction;
use std::time::{Duration, Instant};

/// Seconds for a full-width slide, and for one tap.
const SEEK_SLIDE: f64 = 60.0;
const SEEK_TAP: f64 = 10.0;
/// A finger moves far more often than a player or a screen can follow.
const REST: Duration = Duration::from_millis(30);

/// What the computer should do now.
#[derive(Debug, PartialEq)]
pub enum Order {
    /// Microseconds, back if negative.
    Seek(i64),
    Brightness(f64),
    Volume(f64),
    Unmute,
}

#[derive(Default)]
pub struct Levels {
    /// 0 to 1, None until known.
    pub volume: Option<f64>,
    pub brightness: Option<f64>,
    pub muted: bool,
    /// Seconds, during the current touch.
    pub skipped: f64,
    /// Seconds not yet sent to the player.
    seek: f64,
    pub sent_volume: Option<f64>,
    pub sent_brightness: Option<f64>,
    /// When to send what changed.
    pub due: Option<Instant>,
}

impl Levels {
    pub fn get(&self, what: EdgeAction) -> Option<f64> {
        match what {
            EdgeAction::Volume => self.volume,
            EdgeAction::Brightness => self.brightness,
            EdgeAction::Seek | EdgeAction::Off => None,
        }
    }

    pub fn slide(&mut self, what: EdgeAction, change: f64) -> Option<Order> {
        self.due.get_or_insert_with(|| Instant::now() + REST);
        // Never a black screen, and don't cut volume that was already boosted.
        let moved = |level: f64, low: f64| (level + change).max(low).min(level.max(1.0));
        match what {
            EdgeAction::Seek => {
                self.skipped += change * SEEK_SLIDE;
                self.seek += change * SEEK_SLIDE;
            }
            EdgeAction::Brightness => self.brightness = self.brightness.map(|level| moved(level, 0.01)),
            EdgeAction::Volume => {
                self.volume = self.volume.map(|level| moved(level, 0.0));
                if self.volume.is_some() && self.muted && change > 0.0 {
                    self.muted = false;
                    return Some(Order::Unmute);
                }
            }
            EdgeAction::Off => {}
        }
        None
    }

    pub fn skip(&mut self, forward: bool) {
        self.skipped = if forward { SEEK_TAP } else { -SEEK_TAP };
        self.seek = self.skipped;
        self.due = Some(Instant::now());
    }

    /// `idle`: the last volume has arrived. Until then only the newest is worth keeping.
    pub fn flush(&mut self, idle: bool) -> Vec<Order> {
        self.due = None;
        let mut orders = Vec::new();
        if self.seek.abs() >= 1.0 {
            orders.push(Order::Seek((std::mem::take(&mut self.seek) * 1e6) as i64));
        }
        if let Some(level) = self.brightness.filter(|_| self.brightness != self.sent_brightness) {
            self.sent_brightness = self.brightness;
            orders.push(Order::Brightness(level));
        }
        if let Some(level) = self.volume.filter(|_| idle && self.volume != self.sent_volume) {
            self.sent_volume = self.volume;
            orders.push(Order::Volume(level));
        }
        orders
    }
}
