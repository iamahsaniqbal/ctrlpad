// SPDX-License-Identifier: GPL-3.0-or-later
//! Runs in the background as you: listens to the input service, shows the map, does the actions.
use crate::config::{self, Action, Config, EdgeAction, Item, RUN_DIR, Side};
use crate::levels::Levels;
use crate::map::Map;
use crate::pad::{Done, Pad, Zone, find};
use crate::system::{Computer, Look, System};
use crate::view;
use rustix::event::{PollFd, PollFlags, poll};
use rustix::fs::inotify;
use serde_json::{Value, json};
use std::error::Error;
use std::io::{ErrorKind, Read, Write};
use std::os::fd::{AsFd, OwnedFd};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::sync::mpsc;
use std::time::{Duration, Instant};
use std::{env, fs};

const RETRY: Duration = Duration::from_secs(2);
/// Until the map is off the screen.
const GONE: Duration = Duration::from_millis(200);
/// No more pictures of the map than a screen shows.
const FRAME: Duration = Duration::from_millis(15);

pub struct Agent<C> {
    pub cfg: Config,
    pub pad: Pad,
    pub levels: Levels,
    pub computer: C,
    pub holding: bool,
    pub note: String,
    /// Waits for the key to be let go.
    later: Option<Item>,
    /// Waits for the map to disappear.
    screenshot: Option<(Instant, Item)>,
}

impl<C: Computer> Agent<C> {
    pub fn new(cfg: Config, computer: C) -> Self {
        let (pad, levels) = (Pad::new(1.0, 1.0), Levels::default());
        Self { cfg, pad, levels, computer, holding: false, note: String::new(), later: None, screenshot: None }
    }

    /// One message from the input service.
    pub fn receive(&mut self, message: &Value) {
        let number = |i: usize| message[i].as_f64();
        match (message[0].as_str(), number(1), number(2)) {
            (Some("start"), Some(w), Some(h)) => self.start(w, h),
            (Some("down"), Some(x), Some(y)) => {
                self.note.clear();
                self.levels.skipped = 0.0;
                self.pad.down(&self.cfg, (x, y));
            }
            (Some("move"), Some(x), Some(y)) => {
                if let Some((edge, change)) = self.pad.moved((x, y))
                    && let Some(order) = self.levels.slide(self.cfg.edges.get(edge), change)
                {
                    self.computer.send(order);
                }
            }
            (Some("up"), ..) => self.up(),
            (Some("cancel"), ..) => self.pad.clear(),
            (Some("end"), ..) => {
                self.up(); // letting go of the key finishes the touch, like lifting the finger
                self.end();
                self.screenshot = self.later.take().map(|item| (Instant::now() + GONE, item));
            }
            _ => {}
        }
    }

    fn start(&mut self, w: f64, h: f64) {
        self.pad = Pad::new(w, h);
        (self.holding, self.later) = (true, None);
        self.note.clear();
        self.computer.refresh(&mut self.levels);
    }

    fn up(&mut self) {
        match self.pad.up(&self.cfg) {
            Some(Done::Tap { edge, forward }) if self.cfg.edges.get(edge) == EdgeAction::Seek => {
                self.levels.skip(forward);
                self.note = self.skip_text();
                self.flush();
            }
            Some(Done::Button(i)) => self.act(self.cfg.buttons[i].clone()),
            Some(Done::Shape(path)) => {
                let shapes = self.cfg.shapes.iter().filter_map(|shape| shape.points.as_deref());
                match find(&path, shapes) {
                    Some(i) => self.act(self.cfg.shapes[i].clone()),
                    None => self.note = "No matching shape".into(),
                }
            }
            Some(Done::Tap { .. }) | None => {}
        }
    }

    pub fn end(&mut self) {
        self.pad.clear();
        self.holding = false;
    }

    /// When `tick` has something to do.
    fn due(&self) -> Option<Instant> {
        [self.levels.due, self.screenshot.as_ref().map(|(when, _)| *when)].into_iter().flatten().min()
    }

    pub fn tick(&mut self, now: Instant) {
        if self.levels.due.is_some_and(|due| due <= now) {
            self.flush();
        }
        if let Some((_, item)) = self.screenshot.take_if(|(when, _)| *when <= now) {
            self.computer.run(&item);
        }
    }

    fn flush(&mut self) {
        for order in self.levels.flush(self.computer.idle()) {
            self.computer.send(order);
        }
    }

    // What the user sees

    fn act(&mut self, item: Item) {
        if item.action == Action::Screenshot {
            (self.later, self.note) = (Some(item), "Let go to take the screenshot".into());
        } else if self.computer.run(&item) {
            self.levels.muted ^= item.action == Action::Mute;
            self.note = item.name;
        } else {
            self.note = format!("{}: not available", item.name);
        }
    }

    fn skip_text(&self) -> String {
        format!("{:+.0} s", self.levels.skipped)
    }

    pub fn caption(&self) -> String {
        match self.pad.zone {
            Some(Zone::Edge(side)) => match self.cfg.edges.get(side) {
                EdgeAction::Seek if self.pad.sliding => self.skip_text(),
                EdgeAction::Seek => "Tap or slide".into(),
                EdgeAction::Off => String::new(),
                action => match self.levels.get(action) {
                    Some(level) => format!("{}  {:.0}%", action.label(), level * 100.0),
                    None => action.label().into(),
                },
            },
            Some(Zone::Top) => self.pad.button(&self.cfg).map(|i| self.cfg.buttons[i].name.clone()).unwrap_or_default(),
            Some(Zone::Middle) | None if self.note.is_empty() && !self.cfg.shapes.is_empty() => "Draw a shape here".into(),
            Some(Zone::Middle) | None => self.note.clone(),
        }
    }

    fn fill(&self, ui: &view::MapWindow) {
        let edge = |side| view::edge(&self.cfg, side, |action| self.levels.get(action), self.pad.zone == Some(Zone::Edge(side)));
        ui.set_left(edge(Side::Left));
        ui.set_right(edge(Side::Right));
        ui.set_bottom(edge(Side::Bottom));
        ui.set_pressed(self.pad.button(&self.cfg).map_or(-1, |i| i as i32));
        ui.set_caption(self.caption().into());
        let (w, h) = (f64::from(ui.get_area_width()) / self.pad.w, f64::from(ui.get_area_height()) / self.pad.h);
        let drawn = self.pad.zone == Some(Zone::Middle) && self.pad.path.len() > 1;
        let trail = if drawn { view::path(self.pad.path.iter().map(|(x, y)| (x * w, y * h))) } else { String::new() };
        ui.set_trail(trail.into());
        ui.set_touching(self.pad.at.is_some());
        let (x, y) = self.pad.at.unwrap_or_default();
        ui.set_finger_x(x as f32);
        ui.set_finger_y(y as f32);
    }
}

/// The connection to the input service.
struct Service {
    path: PathBuf,
    sock: Option<UnixStream>,
    buffer: Vec<u8>,
    retry: Instant,
}

impl Service {
    fn connect(&mut self, key: &str) {
        self.retry = Instant::now() + RETRY;
        self.buffer.clear();
        self.sock = UnixStream::connect(&self.path).ok().filter(|sock| sock.set_nonblocking(true).is_ok());
        self.tell(key);
    }

    /// Which key to watch.
    fn tell(&mut self, key: &str) {
        if let Some(sock) = &mut self.sock
            && sock.write_all(format!("{}\n", json!({ "key": key })).as_bytes()).is_err()
        {
            self.sock = None;
        }
    }

    /// The messages that came in.
    fn read(&mut self) -> Vec<Value> {
        let mut data = [0; 4096];
        match self.sock.as_mut().map(|sock| sock.read(&mut data)) {
            Some(Ok(count)) if count > 0 => self.buffer.extend_from_slice(&data[..count]),
            Some(Err(error)) if error.kind() == ErrorKind::WouldBlock => {}
            _ => self.sock = None, // it's gone, or wouldn't have us
        }
        let Some(end) = self.buffer.iter().rposition(|&byte| byte == b'\n') else { return Vec::new() };
        let lines: Vec<u8> = self.buffer.drain(..=end).collect();
        lines.split(|&byte| byte == b'\n').filter_map(|line| serde_json::from_slice(line).ok()).collect()
    }
}

/// Saving replaces the file, which only the folder notices.
fn watch_folder() -> Result<OwnedFd, Box<dyn Error>> {
    let folder = config::path().with_file_name("");
    fs::create_dir_all(&folder)?;
    let watch = inotify::init(inotify::CreateFlags::NONBLOCK | inotify::CreateFlags::CLOEXEC)?;
    // CREATE: for a link, which nobody writes to.
    let changes = inotify::WatchFlags::MOVE | inotify::WatchFlags::CREATE | inotify::WatchFlags::CLOSE_WRITE | inotify::WatchFlags::DELETE;
    inotify::add_watch(&watch, &folder, changes)?;
    Ok(watch)
}

/// The settings may be a link to a file in another folder. Again after every change: it may be a new file.
fn watch_file(watch: &OwnedFd) {
    let changes = inotify::WatchFlags::CLOSE_WRITE | inotify::WatchFlags::ATTRIB | inotify::WatchFlags::MOVE_SELF;
    let _ = inotify::add_watch(watch, config::path(), changes); // no file yet: the folder will tell
}

fn load(agent: &mut Agent<impl Computer>) {
    match Config::load(&config::path()) {
        Ok(cfg) => agent.cfg = cfg,
        Err(error) => {
            eprintln!("ctrlpad: keeping the previous settings, can't read {}: {error}", config::path().display());
        }
    }
}

/// None without a display, or if it won't have us.
fn open_display(agent: &Agent<System>) -> Option<Map> {
    env::var_os("DISPLAY")?;
    let ready = |mut map: Map| {
        map.ui.set_buttons(view::buttons(&agent.cfg));
        agent.fill(&map.ui);
        map.warm_up()?;
        Ok(map)
    };
    Map::new().and_then(ready).inspect_err(|error| eprintln!("ctrlpad: works without the map: {error}")).ok()
}

/// Holds on to this for as long as it runs, so that a second one stops at once.
fn only_one() -> Result<fs::File, Box<dyn Error>> {
    let folder = env::var_os("XDG_RUNTIME_DIR").map_or_else(env::temp_dir, PathBuf::from);
    let lock = fs::OpenOptions::new().write(true).create(true).truncate(false).open(folder.join("ctrlpad.lock"))?;
    match lock.try_lock() {
        Ok(()) => Ok(lock),
        Err(fs::TryLockError::WouldBlock) => Err("ctrlpad is already running".into()),
        Err(fs::TryLockError::Error(error)) => Err(error.into()),
    }
}

pub fn main() -> Result<(), Box<dyn Error>> {
    let _lock = only_one()?;
    // For tests: another input service.
    let path = env::var_os("CTRLPAD_SOCKET").map_or_else(|| PathBuf::from(RUN_DIR).join("input.sock"), PathBuf::from);
    let mut agent = Agent::new(Config::default(), System::new());
    let watch = watch_folder().inspect_err(|error| eprintln!("ctrlpad: changes need a restart: {error}")).ok();
    watch.as_ref().inspect(|watch| watch_file(watch));
    load(&mut agent);
    let (tell, looks) = mpsc::channel::<Look>();
    let ask_look = |system: &System| {
        let tell = tell.clone();
        system.ask_look(move |look| _ = tell.send(look));
    };
    ask_look(&agent.computer);
    let mut map = open_display(&agent);
    let mut service = Service { path, sock: None, buffer: Vec::new(), retry: Instant::now() };
    service.connect(&agent.cfg.key);
    let mut frame = Instant::now();
    let mut stale = false;

    loop {
        let retry = service.sock.is_none().then_some(service.retry);
        let picture = stale.then_some(frame);
        let next = [agent.due(), retry, picture].into_iter().flatten().min();
        let wait = next.map(|next| next.saturating_duration_since(Instant::now()) + Duration::from_micros(500));

        // Which is which: the input service, wpctl, the settings folder, the display.
        let fds = [
            service.sock.as_ref().map(AsFd::as_fd),
            agent.computer.wpctl_output(),
            watch.as_ref().map(AsFd::as_fd),
            map.as_ref().map(Map::fd),
        ];
        let mut asked: Vec<PollFd> = fds.iter().flatten().map(|fd| PollFd::from_borrowed_fd(*fd, PollFlags::IN)).collect();
        match poll(&mut asked, wait.map(TryInto::try_into).transpose()?.as_ref()) {
            Ok(_) | Err(rustix::io::Errno::INTR) => {}
            Err(error) => return Err(error.into()),
        }
        let mut answers = asked.iter().map(|fd| !fd.revents().is_empty());
        let [messages, levels, settings, display] = fds.map(|fd| fd.is_some() && answers.next().unwrap_or(false));

        let was_holding = agent.holding;
        if messages {
            for message in service.read() {
                agent.receive(&message);
                stale = true;
            }
            if service.sock.is_none() {
                agent.end();
            }
        }
        if levels {
            let Agent { computer, levels, .. } = &mut agent;
            computer.wpctl_done(levels);
            stale = true;
        }
        if settings {
            // What changed doesn't matter, only that the queue is empty.
            let mut data = [0; 4096];
            while watch.as_ref().is_some_and(|watch| rustix::io::read(watch, &mut data).is_ok_and(|count| count > 0)) {}
            watch.as_ref().inspect(|watch| watch_file(watch));
            load(&mut agent);
            service.tell(&agent.cfg.key);
            stale = true;
        }
        if service.sock.is_none() && service.retry <= Instant::now() {
            service.connect(&agent.cfg.key);
        }
        agent.tick(Instant::now());

        if map.is_none() && agent.holding && !was_holding {
            map = open_display(&agent); // it may not have been ready when we started
        }
        let Some(map) = &mut map else {
            stale = false;
            continue;
        };
        if display {
            map.events()?;
        }
        let show = agent.holding && agent.cfg.map;
        if show && !map.shown {
            if let Some(look) = looks.try_iter().last() {
                if let Some((red, green, blue)) = look.accent {
                    map.ui.set_accent(slint::Color::from_rgb_f32(red as f32, green as f32, blue as f32));
                }
                if let Some(size) = look.text {
                    map.ui.set_text_size(size as f32);
                }
            }
            map.ui.set_buttons(view::buttons(&agent.cfg));
            agent.fill(&map.ui);
            map.open(agent.pad.h / agent.pad.w)?;
            stale = false;
        } else if map.shown && !show {
            map.hide()?;
        } else if show && stale && frame <= Instant::now() {
            agent.fill(&map.ui);
            map.draw()?;
            (stale, frame) = (false, Instant::now() + FRAME);
        }
        if !map.shown {
            stale = false;
        }
        if was_holding && !agent.holding {
            ask_look(&agent.computer); // for the next time
        }
        map.events()?; // some may have come in with the answers to our questions
    }
}
