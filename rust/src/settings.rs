// SPDX-License-Identifier: GPL-3.0-or-later
//! The settings window. Every change is saved at once and the background app picks it up.
use crate::config::{self, Action, Config, EdgeAction, Item, KEYS, MAX_BUTTONS, MAX_NAME, RUN_DIR, Side};
use crate::pad::{Point, find, normalise};
use crate::system::{Look, start};
use crate::view::{self, Entry, SettingsWindow};
use slint::{ComponentHandle, Model, ModelRc, SharedString, Timer, TimerMode, VecModel};
use std::cell::RefCell;
use std::error::Error;
use std::rc::Rc;
use std::time::Duration;
use std::{env, fs};

/// Smaller strokes are more likely a slip than a shape.
const SMALLEST: f64 = 40.0;

struct Settings {
    ui: slint::Weak<SettingsWindow>,
    cfg: RefCell<Config>,
    buttons: Rc<VecModel<Entry>>,
    shapes: Rc<VecModel<Entry>>,
    /// The stroke on the page for a new shape.
    stroke: RefCell<Vec<Point>>,
}

fn status() -> String {
    match fs::read_to_string(format!("{RUN_DIR}/touchpad")) {
        Ok(name) if name.is_empty() => "No touchpad found on this computer.".into(),
        Ok(name) => format!("Ready. Using {name}."),
        Err(_) => "The CtrlPad input service isn't running. Start it with: systemctl start ctrlpad-input".into(),
    }
}

fn labels(labels: impl Iterator<Item = &'static str>) -> ModelRc<SharedString> {
    ModelRc::new(VecModel::from_iter(labels.map(Into::into)))
}

fn entry(item: &Item) -> Entry {
    let choices = Action::choices(item.action);
    let picture = |points: &Vec<Point>| view::path(points.iter().map(|(x, y)| (50.0 + x * 80.0, 50.0 + y * 80.0)));
    Entry {
        name: item.name.as_str().into(),
        choice: choices.iter().position(|&action| action == item.action).map_or(0, |i| i as i32),
        choices: labels(choices.into_iter().map(Action::label)),
        command: item.command.as_str().into(),
        runs_command: item.action == Action::Command,
        picture: item.points.as_ref().map(picture).unwrap_or_default().into(),
    }
}

/// What a name becomes that was typed: a full one takes no more letters, and a long one that was pasted is cut.
fn shortened(before: &str, name: &str) -> String {
    let (old, new) = (before.chars().count(), name.chars().count());
    if old == MAX_NAME && new > old { before.into() } else { name.chars().take(MAX_NAME).collect() }
}

impl Settings {
    fn list(&self, shapes: bool) -> &Rc<VecModel<Entry>> {
        if shapes { &self.shapes } else { &self.buttons }
    }

    /// Changes the settings, then the preview and the file.
    fn change(&self, change: impl FnOnce(&mut Config)) {
        change(&mut self.cfg.borrow_mut());
        let (cfg, Some(ui)) = (self.cfg.borrow(), self.ui.upgrade()) else { return };
        self.preview(&ui, &cfg);
        if let Err(error) = cfg.save(&config::path()) {
            ui.set_warning(format!("Couldn't save your settings: {error}").into());
        }
    }

    fn preview(&self, ui: &SettingsWindow, cfg: &Config) {
        let level = |action| match action {
            EdgeAction::Volume => Some(0.6),
            EdgeAction::Brightness => Some(0.8),
            EdgeAction::Seek | EdgeAction::Off => None,
        };
        ui.set_pad_buttons(view::buttons(cfg));
        ui.set_pad_left(view::edge(cfg, Side::Left, level, false));
        ui.set_pad_right(view::edge(cfg, Side::Right, level, false));
        ui.set_pad_bottom(view::edge(cfg, Side::Bottom, level, false));
        ui.set_can_add_button(cfg.buttons.len() < MAX_BUTTONS);
    }

    /// The key, the edges or the check box.
    fn basics(&self) {
        let Some(ui) = self.ui.upgrade() else { return };
        let edge = |choice: i32| EdgeAction::ALL.get(choice as usize).copied().unwrap_or(EdgeAction::Off);
        self.change(|cfg| {
            if let Some(key) = KEYS.get(ui.get_key() as usize) {
                cfg.key = key.0.into();
            }
            cfg.edges = config::Edges { left: edge(ui.get_left()), right: edge(ui.get_right()), bottom: edge(ui.get_bottom()) };
            cfg.map = ui.get_show_map();
        });
    }

    /// A name or a command was typed.
    fn edited(&self, shapes: bool, row: i32) {
        let row = row as usize;
        let Some(entry) = self.list(shapes).row_data(row) else { return };
        self.change(|cfg| {
            if let Some(item) = items(cfg, shapes).get_mut(row) {
                (item.name, item.command) = (entry.name.into(), entry.command.into());
            }
        });
    }

    fn picked(&self, shapes: bool, row: i32, label: &str) {
        let row = row as usize;
        let Some(mut entry) = self.list(shapes).row_data(row) else { return };
        self.change(|cfg| {
            let Some(item) = items(cfg, shapes).get_mut(row) else { return };
            let Some(action) = Action::ALL.into_iter().find(|action| action.label() == label) else { return };
            if item.name.is_empty() || item.name == item.action.label() {
                item.name = label.into(); // not renamed by hand
            }
            item.action = action;
            (entry.name, entry.runs_command) = (item.name.as_str().into(), action == Action::Command);
        });
        self.list(shapes).set_row_data(row, entry);
    }

    fn removed(&self, shapes: bool, row: i32) {
        let row = row as usize;
        if row < self.list(shapes).row_count() {
            self.list(shapes).remove(row);
            self.change(|cfg| _ = items(cfg, shapes).remove(row));
        }
    }

    fn add(&self, shapes: bool, item: Item) {
        self.list(shapes).push(entry(&item));
        self.change(|cfg| items(cfg, shapes).push(item));
    }

    // The page for a new shape

    fn draw(&self, at: Point, first: bool) {
        let mut stroke = self.stroke.borrow_mut();
        if first {
            stroke.clear();
        }
        stroke.push(at);
        if let Some(ui) = self.ui.upgrade() {
            ui.set_stroke(view::path(stroke.iter().copied()).into());
        }
    }

    fn drawn(&self) {
        let (stroke, cfg, Some(ui)) = (self.stroke.borrow(), self.cfg.borrow(), self.ui.upgrade()) else { return };
        let spread = |of: fn(&Point) -> f64| {
            let (low, high) = stroke.iter().map(of).fold((f64::MAX, f64::MIN), |(low, high), v| (low.min(v), high.max(v)));
            high - low
        };
        let good = spread(|p| p.0).max(spread(|p| p.1)) >= SMALLEST;
        let same = find(&stroke, cfg.shapes.iter().filter_map(|shape| shape.points.as_deref())).map(|i| &cfg.shapes[i].name);
        ui.set_shape_good(good);
        ui.set_shape_hint(match same {
            _ if !good => "Too small. Draw it bigger.".into(),
            Some(name) => format!("This looks a lot like “{name}”. CtrlPad may mix them up.").into(),
            None => SharedString::default(),
        });
    }

    fn saved(&self, name: &str) {
        let name = Some(shortened("", name.trim())).filter(|name| !name.is_empty()).unwrap_or_else(|| "Shape".into());
        let points = Some(normalise(&self.stroke.borrow()));
        self.add(true, Item { name, points, ..Item::new(Action::PlayPause) });
        if let Some(ui) = self.ui.upgrade() {
            ui.set_drawing(false);
        }
    }
}

fn items(cfg: &mut Config, shapes: bool) -> &mut Vec<Item> {
    if shapes { &mut cfg.shapes } else { &mut cfg.buttons }
}

/// The settings, and what to tell the user if the file was broken.
fn load() -> Result<(Config, String), Box<dyn Error>> {
    match Config::load(&config::path()) {
        Ok(cfg) => Ok((cfg, String::new())),
        Err(error) => {
            let (broken, kept) = (config::path(), config::path().with_extension("broken.json"));
            fs::rename(broken, &kept)?;
            let kept = kept.display();
            let warning =
                format!("Your settings file couldn't be read, so CtrlPad is starting fresh.\nThe old file is kept at {kept}\n\n{error}");
            Ok((Config::default(), warning))
        }
    }
}

pub fn main() -> Result<(), Box<dyn Error>> {
    let (cfg, warning) = load()?;
    let program = env::current_exe()?;
    start(&program.to_string_lossy(), &["agent"]); // does nothing if it's already running

    let ui = SettingsWindow::new()?;
    slint::set_xdg_app_id("ctrlpad")?;
    ui.set_font(view::font());
    if let Some(size) = Look::now().text {
        ui.set_text_size(size as f32);
    }
    ui.set_warning(warning.into());
    ui.set_status(status().into());
    let (timer, window) = (Timer::default(), ui.as_weak());
    timer.start(TimerMode::Repeated, Duration::from_secs(2), move || {
        // Setting the same text again would undo a selection.
        if let Some(ui) = window.upgrade().filter(|ui| ui.get_status() != status().as_str()) {
            ui.set_status(status().into());
        }
    });

    ui.set_keys(labels(KEYS.iter().map(|key| key.1)));
    ui.set_edge_actions(labels(EdgeAction::ALL.into_iter().map(EdgeAction::label)));
    let edge = |side| EdgeAction::ALL.iter().position(|&action| action == cfg.edges.get(side)).map_or(0, |i| i as i32);
    ui.set_key(KEYS.iter().position(|key| key.0 == cfg.key).map_or(0, |i| i as i32));
    ui.set_left(edge(Side::Left));
    ui.set_right(edge(Side::Right));
    ui.set_bottom(edge(Side::Bottom));
    ui.set_show_map(cfg.map);

    let settings = Rc::new(Settings {
        ui: ui.as_weak(),
        buttons: Rc::new(cfg.buttons.iter().map(entry).collect()),
        shapes: Rc::new(cfg.shapes.iter().map(entry).collect()),
        cfg: RefCell::new(cfg),
        stroke: RefCell::default(),
    });
    settings.preview(&ui, &settings.cfg.borrow());
    ui.set_buttons(settings.buttons.clone().into());
    ui.set_shapes(settings.shapes.clone().into());

    ui.on_shortened(|before, name| shortened(&before, &name).into());
    let on = |act: fn(&Settings)| {
        let settings = settings.clone();
        move || act(&settings)
    };
    ui.on_basics_changed(on(Settings::basics));
    ui.on_add_button(on(|settings| settings.add(false, Item::new(Action::PlayPause))));
    ui.on_shape_released(on(Settings::drawn));
    let this = settings.clone();
    ui.on_edited(move |shapes, row| this.edited(shapes, row));
    let this = settings.clone();
    ui.on_picked(move |shapes, row, label| this.picked(shapes, row, &label));
    let this = settings.clone();
    ui.on_removed(move |shapes, row| this.removed(shapes, row));
    let this = settings.clone();
    ui.on_shape_pressed(move |x, y| this.draw((x.into(), y.into()), true));
    let this = settings.clone();
    ui.on_shape_dragged(move |x, y| this.draw((x.into(), y.into()), false));
    let this = settings.clone();
    ui.on_shape_saved(move |name| this.saved(&name));
    Ok(ui.run()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_full_name_takes_no_more_letters() {
        let full = "ABCDEFGHIJKLMNOPQRSTUVWX";
        assert_eq!(shortened("AB", "ABC"), "ABC");
        assert_eq!(shortened(full, "ABCDEFGHIJKL-MNOPQRSTUVWX"), full);
        assert_eq!(shortened(full, &full[1..]), full[1..]);
        assert_eq!(shortened("", &format!("{full}YZ")), full);
        assert_eq!(shortened(&format!("{full}YZ"), &format!("{full}Y")), full, "written by hand, longer than allowed");
    }

    /// Outside KDE, "Show desktop" is only offered because it was picked before.
    #[test]
    fn what_the_list_shows_is_what_is_saved() {
        let item = Item::new(Action::ShowDesktop);
        let settings = Settings {
            ui: slint::Weak::default(),
            buttons: Rc::new([entry(&item)].into_iter().collect()),
            shapes: Rc::default(),
            cfg: RefCell::new(Config { buttons: vec![item], ..Config::default() }),
            stroke: RefCell::default(),
        };
        for action in [Action::Screenshot, Action::ShowDesktop] {
            settings.picked(false, 0, action.label());
            assert_eq!(settings.cfg.borrow().buttons[0].action, action);
        }
    }
}
