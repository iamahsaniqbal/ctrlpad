// SPDX-License-Identifier: GPL-3.0-or-later
//! CtrlPad: hold a key and the touchpad becomes a control pad.
mod agent;
mod config;
mod input;
mod levels;
mod map;
mod pad;
mod settings;
mod system;
#[cfg(test)]
mod tests;
mod view;

use std::process::ExitCode;

const USAGE: &str = "usage: ctrlpad [settings | agent | input | --version]

  settings  open the settings window (default)
  agent     run in the background (starts by itself when you log in)
  input     the input service (started by systemd)";

fn main() -> ExitCode {
    let result = match std::env::args().nth(1).as_deref() {
        None | Some("settings") => settings::main(),
        Some("agent") => agent::main(),
        Some("input") => input::main().map_err(Into::into),
        Some("--version") => {
            println!(env!("CARGO_PKG_VERSION"));
            Ok(())
        }
        Some(_) => Err(USAGE.into()),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}
