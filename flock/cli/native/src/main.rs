//! The `flock` command, for the hub's commands that make a call or two: it starts in milliseconds
//! where Python takes a tenth of a second or more.
//!
//! Python's `flock` is the reference. This one answers a command only when it understands all of it, and
//! hands over everything else before sending a request that changes anything: other commands, `--help`,
//! a mistake in the arguments, a question to ask, a missing sign-in, a proxy in the environment. So each
//! message and rule that isn't here has one home, in Python. `FLOCK_NATIVE=0` always hands over.

/// Prints a line of an error. When nobody reads it any more, the command stops with exit code 1, as
/// Python's does.
macro_rules! complain {
    ($($part:tt)*) => {
        if std::io::Write::write_fmt(&mut std::io::stderr(), format_args!("{}\n", format_args!($($part)*))).is_err() {
            std::process::exit(1);
        }
    };
}

mod api;
mod args;
mod commands;
mod json;
mod names;
mod python;

use commands::End;

fn main() {
    let given: Vec<_> = std::env::args_os().skip(1).collect();
    let native = std::env::var_os("FLOCK_NATIVE").is_none_or(|value| value != "0");
    let end = match args::parse(&given) {
        Some(parsed) if native => commands::run(&parsed),
        _ => End::Python,
    };
    let code = match end {
        End::Done => 0,
        End::Failed => 1,
        End::Error(message) => {
            complain!("Error: {message}");
            1
        }
        End::Python => python::hand_over(&given),
    };
    std::process::exit(code);
}
