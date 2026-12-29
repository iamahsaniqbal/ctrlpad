// SPDX-License-Identifier: GPL-3.0-or-later
//! The control pad on screen. Never takes focus or clicks.
//!
//! X11 (XWayland) on purpose: Wayland has no way, on every desktop, to place a window or keep it on top.
use crate::view::{self, MapWindow};
use slint::platform::software_renderer::{MinimalSoftwareWindow, PremultipliedRgbaColor, RepaintBufferType, TargetPixel};
use slint::platform::{Platform, WindowAdapter, WindowEvent, set_platform, update_timers_and_animations};
use slint::{ComponentHandle, PhysicalSize, PlatformError};
use std::error::Error;
use std::os::fd::{AsFd, BorrowedFd};
use std::rc::Rc;
use x11rb::connection::{Connection, RequestConnection as _};
use x11rb::protocol::xproto::{
    AtomEnum, ClipOrdering, ColormapAlloc, ConfigureWindowAux, ConnectionExt as _, CreateGCAux, CreateWindowAux, EventMask, ImageFormat,
    PropMode, Rectangle, StackMode, VisualClass, WindowClass,
};
use x11rb::protocol::{Event, randr::ConnectionExt as _, shape, shape::ConnectionExt as _};
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;

/// At a scale of 100%.
const WIDTH: f64 = 460.0;
const MARGIN: f64 = 48.0;

/// The way an X server on the same computer wants it, already multiplied by alpha.
#[derive(Clone, Copy, Default)]
struct Pixel {
    blue: u8,
    green: u8,
    red: u8,
    alpha: u8,
}

impl TargetPixel for Pixel {
    fn blend(&mut self, over: PremultipliedRgbaColor) {
        let rest = u16::from(u8::MAX - over.alpha);
        let mix = |under: u8, over: u8| over.saturating_add(((u16::from(under) * rest + 127) / 255) as u8);
        *self = Self {
            blue: mix(self.blue, over.blue),
            green: mix(self.green, over.green),
            red: mix(self.red, over.red),
            alpha: mix(self.alpha, over.alpha),
        };
    }

    fn from_rgb(red: u8, green: u8, blue: u8) -> Self {
        Self { blue, green, red, alpha: u8::MAX }
    }

    fn background() -> Self {
        Self::default()
    }
}

/// Lets Slint draw into memory, without a window of its own.
struct Offscreen(Rc<MinimalSoftwareWindow>);

impl Platform for Offscreen {
    fn create_window_adapter(&self) -> Result<Rc<dyn WindowAdapter>, PlatformError> {
        Ok(self.0.clone())
    }
}

pub struct Map {
    conn: RustConnection,
    root: u32,
    window: u32,
    gc: u32,
    canvas: Rc<MinimalSoftwareWindow>,
    pub ui: MapWindow,
    pixels: Vec<Pixel>,
    /// In pixels.
    size: (u16, u16),
    pub shown: bool,
}

impl Map {
    pub fn new() -> Result<Self, Box<dyn Error>> {
        let (conn, number) = x11rb::connect(None)?;
        let screen = &conn.setup().roots[number];
        let deep = screen.allowed_depths.iter().find(|depth| depth.depth == 32);
        let visual = deep.and_then(|depth| depth.visuals.iter().find(|visual| visual.class == VisualClass::TRUE_COLOR));
        let visual = visual.ok_or("this display can't show see-through windows")?.visual_id;
        let (root, window, colours, gc) = (screen.root, conn.generate_id()?, conn.generate_id()?, conn.generate_id()?);
        conn.create_colormap(ColormapAlloc::NONE, colours, root, visual)?;
        let look = CreateWindowAux::new().override_redirect(1).colormap(colours).border_pixel(0).event_mask(EventMask::EXPOSURE);
        conn.create_window(32, window, root, 0, 0, 1, 1, 0, WindowClass::INPUT_OUTPUT, visual, &look)?;
        conn.create_gc(gc, window, &CreateGCAux::new())?;
        conn.change_property8(PropMode::REPLACE, window, AtomEnum::WM_NAME, AtomEnum::STRING, b"CtrlPad")?;
        conn.change_property8(PropMode::REPLACE, window, AtomEnum::WM_CLASS, AtomEnum::STRING, b"ctrlpad\0ctrlpad\0")?;
        // Clicks go to what is underneath.
        conn.shape_rectangles(shape::SO::SET, shape::SK::INPUT, ClipOrdering::UNSORTED, window, 0, 0, &[])?;
        conn.flush()?;

        let canvas = MinimalSoftwareWindow::new(RepaintBufferType::ReusedBuffer);
        set_platform(Box::new(Offscreen(canvas.clone()))).map_err(|error| error.to_string())?;
        let ui = MapWindow::new()?;
        ui.set_font(view::font());
        ui.show()?;
        Ok(Self { conn, root, window, gc, canvas, ui, pixels: Vec::new(), size: (0, 0), shown: false })
    }

    pub fn fd(&self) -> BorrowedFd<'_> {
        self.conn.stream().as_fd()
    }

    /// Where the map goes: the part of the main screen that panels leave free.
    fn free_area(&self) -> Result<Rectangle, Box<dyn Error>> {
        let monitors = self.conn.randr_get_monitors(self.root, true)?.reply()?.monitors;
        let main = match monitors.iter().find(|monitor| monitor.primary).or(monitors.first()) {
            Some(main) => Rectangle { x: main.x, y: main.y, width: main.width, height: main.height },
            None => {
                // The only screen is asleep or unplugged.
                let all = self.conn.get_geometry(self.root)?.reply()?;
                Rectangle { x: 0, y: 0, width: all.width, height: all.height }
            }
        };
        let atom = self.conn.intern_atom(false, b"_NET_WORKAREA")?.reply()?.atom;
        let free = self.conn.get_property(false, self.root, atom, AtomEnum::CARDINAL, 0, 4)?.reply()?;
        let free: Vec<i32> = free.value32().into_iter().flatten().map(|value| value as i32).collect();
        // With more screens the free area is around all of them, which says nothing about one.
        let &[x, y, width, height] = free.as_slice() else { return Ok(main) };
        if monitors.len() > 1 {
            return Ok(main);
        }
        let shared = |from: i16, size: u16, other: i32, other_size: i32| {
            let start = i32::from(from).max(other);
            (start, (i32::from(from) + i32::from(size)).min(other + other_size) - start)
        };
        let ((x, width), (y, height)) = (shared(main.x, main.width, x, width), shared(main.y, main.height, y, height));
        if width <= 0 || height <= 0 {
            return Ok(main);
        }
        Ok(Rectangle { x: x as i16, y: y as i16, width: width as u16, height: height as u16 })
    }

    /// Finds the fonts for what is on the map, which can take a moment the first time.
    pub fn warm_up(&mut self) -> Result<(), Box<dyn Error>> {
        self.resize(0.6)?;
        self.render();
        Ok(())
    }

    /// Returns the scale of the screen.
    fn resize(&mut self, along: f64) -> Result<f64, Box<dyn Error>> {
        let settings = x11rb::resource_manager::new_from_default(&self.conn)?;
        let scale = settings.get_value::<f64>("Xft.dpi", "").ok().flatten().map_or(1.0, |dpi| (dpi / 96.0).clamp(1.0, 4.0));
        let height = (WIDTH * along.clamp(0.45, 0.8)).round();
        let size = ((WIDTH * scale).round() as u16, (height * scale).round() as u16);
        if size != self.size {
            self.size = size;
            self.pixels = vec![Pixel::default(); usize::from(size.0) * usize::from(size.1)];
            self.canvas.dispatch_event(WindowEvent::ScaleFactorChanged { scale_factor: scale as f32 });
            self.canvas.set_size(PhysicalSize::new(size.0.into(), size.1.into()));
        }
        Ok(scale)
    }

    /// Shows the map in the shape of a pad that is `along` times as high as it is wide.
    /// Set what is on it first.
    pub fn open(&mut self, along: f64) -> Result<(), Box<dyn Error>> {
        let area = self.free_area()?;
        let scale = self.resize(along)?;
        let size = self.size;
        let x = i32::from(area.x) + (i32::from(area.width) - i32::from(size.0)) / 2;
        let y = i32::from(area.y) + i32::from(area.height) - i32::from(size.1) - (MARGIN * scale) as i32;
        let place = ConfigureWindowAux::new().x(x).y(y).width(u32::from(size.0)).height(u32::from(size.1));
        self.conn.configure_window(self.window, &place.stack_mode(StackMode::ABOVE))?;
        self.render(); // first, or an empty map would show for a moment
        self.conn.map_window(self.window)?;
        self.shown = true;
        self.put_all()
    }

    pub fn hide(&mut self) -> Result<(), Box<dyn Error>> {
        self.shown = false;
        self.conn.unmap_window(self.window)?;
        Ok(self.conn.flush()?)
    }

    /// Draws what changed in memory, and says where that is.
    fn render(&mut self) -> Vec<(usize, usize, usize, usize)> {
        update_timers_and_animations();
        let (pixels, width) = (&mut self.pixels, usize::from(self.size.0));
        let mut changed = Vec::new();
        self.canvas.draw_if_needed(|renderer| {
            let region = renderer.render(pixels, width);
            changed.extend(region.iter().map(|(at, size)| (at.x as usize, at.y as usize, size.width as usize, size.height as usize)));
        });
        changed
    }

    /// Shows what changed.
    pub fn draw(&mut self) -> Result<(), Box<dyn Error>> {
        for (x, y, width, height) in self.render() {
            self.put(x, y, width, height)?;
        }
        Ok(self.conn.flush()?)
    }

    fn put_all(&self) -> Result<(), Box<dyn Error>> {
        self.put(0, 0, self.size.0.into(), self.size.1.into())?;
        Ok(self.conn.flush()?)
    }

    fn put(&self, x: usize, y: usize, width: usize, height: usize) -> Result<(), Box<dyn Error>> {
        let rows = ((self.conn.maximum_request_bytes() - 64) / (4 * width.max(1))).max(1);
        for top in (y..y + height).step_by(rows) {
            let rows = rows.min(y + height - top);
            let line = |line: usize| &self.pixels[line * usize::from(self.size.0) + x..][..width];
            let data: Vec<u8> =
                (top..top + rows).flat_map(line).flat_map(|pixel| [pixel.blue, pixel.green, pixel.red, pixel.alpha]).collect();
            let (window, gc) = (self.window, self.gc);
            self.conn.put_image(ImageFormat::Z_PIXMAP, window, gc, width as u16, rows as u16, x as i16, top as i16, 0, 32, &data)?;
        }
        Ok(())
    }

    /// Fails if the display is gone.
    pub fn events(&mut self) -> Result<(), Box<dyn Error>> {
        let mut covered = false;
        while let Some(event) = self.conn.poll_for_event()? {
            covered |= matches!(event, Event::Expose(_));
        }
        if covered && self.shown { self.put_all() } else { Ok(()) }
    }
}
