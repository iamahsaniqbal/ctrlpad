// SPDX-License-Identifier: GPL-3.0-or-later
//! Turns finger positions into what the user meant. No windows, no devices, no I/O.
//!
//! Positions come in as fractions of the pad (0..1, origin top left); distances are in mm.
use crate::config::{Config, EdgeAction, Side};

pub type Point = (f64, f64);

// Zone sizes, as fractions of the pad. The map in ui/map.slint draws the same ones.
pub const SIDE: f64 = 0.15;
pub const TOP: f64 = 0.22;
pub const BOTTOM: f64 = 0.20;
/// Less travel than this is a tap, more is a slide.
const TAP_MM: f64 = 3.0;
/// Shorter strokes are too small to be a drawn shape.
const SHAPE_MM: f64 = 15.0;
pub const POINTS: usize = 32;
/// Largest average distance (shape size = 1) that still counts as a match.
const MATCH: f64 = 0.11;

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Zone {
    Top,
    Middle,
    Edge(Side),
}

/// What a finished touch asks for.
#[derive(Debug, PartialEq)]
pub enum Done {
    Tap { edge: Side, forward: bool },
    Button(usize),
    Shape(Vec<Point>),
}

/// One hold of the key: feed it down/moved/up, get back what to do.
pub struct Pad {
    pub w: f64,
    pub h: f64,
    pub zone: Option<Zone>,
    pub at: Option<Point>,
    pub path: Vec<Point>,
    pub sliding: bool,
}

impl Pad {
    pub fn new(w: f64, h: f64) -> Self {
        Self { w, h, zone: None, at: None, path: Vec::new(), sliding: false }
    }

    pub fn clear(&mut self) {
        *self = Self::new(self.w, self.h);
    }

    fn zone_at(&self, cfg: &Config, (x, y): Point) -> Zone {
        let on = |side| cfg.edges.get(side) != EdgeAction::Off;
        if y < TOP && !cfg.buttons.is_empty() {
            Zone::Top
        } else if x < SIDE && on(Side::Left) {
            Zone::Edge(Side::Left)
        } else if x > 1.0 - SIDE && on(Side::Right) {
            Zone::Edge(Side::Right)
        } else if y > 1.0 - BOTTOM && on(Side::Bottom) {
            Zone::Edge(Side::Bottom)
        } else {
            Zone::Middle
        }
    }

    /// Index of the top button under the finger, if any. Sliding off the row cancels.
    pub fn button(&self, cfg: &Config) -> Option<usize> {
        let (x, y) = self.at.filter(|_| self.zone == Some(Zone::Top))?;
        let last = cfg.buttons.len().checked_sub(1)?;
        (y <= TOP * 1.4).then(|| ((x * cfg.buttons.len() as f64) as usize).min(last))
    }

    pub fn down(&mut self, cfg: &Config, at: Point) {
        self.clear();
        self.at = Some(at);
        self.zone = Some(self.zone_at(cfg, at));
        self.path = vec![(at.0 * self.w, at.1 * self.h)];
    }

    /// The edge a finger slides along and how far, where a full-length slide adds up to 1.
    pub fn moved(&mut self, at: Point) -> Option<(Side, f64)> {
        let zone = self.zone?;
        let old = self.at.replace(at)?;
        let point = (at.0 * self.w, at.1 * self.h);
        match zone {
            Zone::Top => {}
            Zone::Middle => {
                if dist(point, *self.path.last()?) >= 0.5 {
                    self.path.push(point);
                }
            }
            Zone::Edge(Side::Bottom) if self.sliding => {
                return Some((Side::Bottom, (at.0 - old.0) / (1.0 - 2.0 * SIDE)));
            }
            Zone::Edge(side) if self.sliding => return Some((side, (old.1 - at.1) / (1.0 - TOP))),
            Zone::Edge(_) => self.sliding = dist(point, self.path[0]) > TAP_MM,
        }
        None
    }

    pub fn up(&mut self, cfg: &Config) -> Option<Done> {
        let button = self.button(cfg);
        let touch = std::mem::replace(self, Self::new(self.w, self.h));
        match touch.zone? {
            Zone::Top => button.map(Done::Button),
            Zone::Middle => (length(&touch.path) >= SHAPE_MM).then_some(Done::Shape(touch.path)),
            Zone::Edge(_) if touch.sliding => None,
            Zone::Edge(edge) => {
                let (x, y) = touch.at?;
                let forward = if edge == Side::Bottom { x > 0.5 } else { y < (1.0 + TOP) / 2.0 };
                Some(Done::Tap { edge, forward })
            }
        }
    }
}

// Shape matching: the $P point-cloud recogniser (Vatavu, Anthony, Wobbrock 2012).
// It ignores where a stroke starts and which way it goes, so a circle is a circle.

pub fn dist(a: Point, b: Point) -> f64 {
    (a.0 - b.0).hypot(a.1 - b.1)
}

pub fn length(points: &[Point]) -> f64 {
    points.windows(2).map(|pair| dist(pair[0], pair[1])).sum()
}

/// Resample to `POINTS` evenly spaced points, scale to size 1, centre on (0, 0).
/// Empty if the stroke goes nowhere.
pub fn normalise(points: &[Point]) -> Vec<Point> {
    let step = length(points) / (POINTS - 1) as f64;
    if !step.is_finite() || step == 0.0 {
        return Vec::new();
    }
    let (mut out, mut gone, mut prev) = (vec![points[0]], 0.0, points[0]);
    for &p in &points[1..] {
        loop {
            let d = dist(prev, p);
            if d == 0.0 || gone + d < step || out.len() == POINTS {
                break;
            }
            let t = (step - gone) / d;
            prev = (prev.0 + t * (p.0 - prev.0), prev.1 + t * (p.1 - prev.1));
            out.push(prev);
            gone = 0.0;
        }
        gone += dist(prev, p);
        prev = p;
    }
    out.resize(POINTS, prev);
    let measure = |of: fn(&Point) -> f64| {
        let (low, high) = out.iter().map(of).fold((f64::MAX, f64::MIN), |(l, h), v| (l.min(v), h.max(v)));
        (high - low, out.iter().map(of).sum::<f64>() / POINTS as f64)
    };
    let ((width, cx), (height, cy)) = (measure(|p| p.0), measure(|p| p.1));
    let size = width.max(height);
    out.iter().map(|p| ((p.0 - cx) / size, (p.1 - cy) / size)).collect()
}

fn cloud_distance(a: &[Point], b: &[Point], start: usize) -> f64 {
    let (mut free, mut total, mut weights) = (b.to_vec(), 0.0, 0.0);
    for k in 0..POINTS.min(b.len()) {
        let p = a[(start + k) % a.len()];
        let away = |q: &Point| (p.0 - q.0).powi(2) + (p.1 - q.1).powi(2);
        let nearest = (1..free.len()).fold(0, |best, i| if away(&free[i]) < away(&free[best]) { i } else { best });
        let weight = 1.0 - k as f64 / POINTS as f64;
        total += weight * dist(p, free.remove(nearest));
        weights += weight;
    }
    total / weights
}

/// How far apart two normalised shapes are. 0 is identical.
pub fn difference(a: &[Point], b: &[Point]) -> f64 {
    let starts = (0..POINTS).step_by(POINTS.isqrt());
    starts.map(|i| cloud_distance(a, b, i).min(cloud_distance(b, a, i))).fold(f64::INFINITY, f64::min)
}

/// Which of `shapes` the stroke `path` looks like, if any.
pub fn find<'a>(path: &[Point], shapes: impl Iterator<Item = &'a [Point]>) -> Option<usize> {
    let drawn = normalise(path);
    if drawn.is_empty() {
        return None;
    }
    let scored = shapes.map(|shape| difference(&drawn, shape)).enumerate();
    let (best, away) = scored.min_by(|a, b| a.1.total_cmp(&b.1))?;
    (away <= MATCH).then_some(best)
}
