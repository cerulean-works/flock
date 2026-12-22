//! Handing a command to Python's `flock`.

use std::ffi::OsString;
use std::io::Read;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;

/// Becomes Python's `flock` with the same arguments. Returns only when there is none.
pub fn hand_over(given: &[OsString]) -> i32 {
    let Some(python) = find() else {
        eprintln!(
            "Error: this command needs Flock's Python package. Activate the environment it's installed in, or run it \
             from a checkout after uv sync."
        );
        return 1;
    };
    let error = Command::new(&python).args(given).exec();
    eprintln!("Error: couldn't run {}: {error}", python.display());
    1
}

/// `FLOCK_PYTHON`, else the active environment's `flock`, else that of the nearest `.venv` here or
/// above, else the first on `PATH`.
fn find() -> Option<PathBuf> {
    let mut places: Vec<PathBuf> = Vec::new();
    places.extend(std::env::var_os("FLOCK_PYTHON").map(PathBuf::from));
    places.extend(std::env::var_os("VIRTUAL_ENV").map(|folder| Path::new(&folder).join("bin/flock")));
    if let Ok(here) = std::env::current_dir() {
        places.extend(here.ancestors().map(|folder| folder.join(".venv/bin/flock")));
    }
    if let Some(path) = std::env::var_os("PATH") {
        places.extend(std::env::split_paths(&path).map(|folder| folder.join("flock")));
    }
    places.into_iter().find(|place| is_python_flock(place))
}

/// Whether `place` is the script Python's packaging writes for `flock`, and not this program or
/// util-linux's `flock`, which locks files.
fn is_python_flock(place: &Path) -> bool {
    let mut start = Vec::new();
    let read = std::fs::File::open(place).and_then(|file| file.take(4096).read_to_end(&mut start));
    read.is_ok() && start.starts_with(b"#!") && String::from_utf8_lossy(&start).contains("flock.cli.main")
}
