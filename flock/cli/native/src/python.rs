//! Handing a command to Python's `flock`.

use std::ffi::OsString;
use std::io::Read;
use std::os::unix::fs::MetadataExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;

/// The command that locks files, which many scripts run and which has the same name.
const LOCKING_FLOCK: &str = "/usr/bin/flock";

/// Becomes Python's `flock` with the same arguments, or the one that locks files when they are its own.
/// Returns only when there is none.
pub fn hand_over(given: &[OsString]) -> i32 {
    if locks_a_file(given) && !is_this_program(Path::new(LOCKING_FLOCK)) && Path::new(LOCKING_FLOCK).exists() {
        let error = Command::new(LOCKING_FLOCK).args(given).exec();
        eprintln!("Error: couldn't run {LOCKING_FLOCK}: {error}");
        return 1;
    }
    if let Some(set) = std::env::var_os("FLOCK_PYTHON").filter(|set| is_this_program(Path::new(set))) {
        eprintln!("Error: FLOCK_PYTHON is {}, which isn't Python's flock.", Path::new(&set).display());
        return 1;
    }
    let Some(python) = find() else {
        eprintln!(
            "Error: this command needs Flock's Python package. Activate the environment it's installed in, or run it \
             from a checkout after uv sync."
        );
        return 1;
    };
    let mut command = Command::new(&python);
    // `flock s3 configure` writes down the first `flock` on PATH, which should be the one it runs in.
    if let (Some(folder), Some(path)) = (python.parent(), std::env::var_os("PATH")) {
        let folders = std::iter::once(folder.to_path_buf()).chain(std::env::split_paths(&path));
        command.env("PATH", std::env::join_paths(folders).unwrap_or(path));
    }
    let error = command.args(given).exec();
    eprintln!("Error: couldn't run {}: {error}", python.display());
    1
}

/// Whether the arguments are for the `flock` that locks files: its options, a file's path or a number.
/// No command of Flock's looks like one.
fn locks_a_file(given: &[OsString]) -> bool {
    let first = given.first().map(|arg| arg.to_string_lossy()).unwrap_or_default();
    let number = !first.is_empty() && first.bytes().all(|b| b.is_ascii_digit());
    number || first.contains('/') || (first.starts_with('-') && first != "--help")
}

fn is_this_program(place: &Path) -> bool {
    let this = std::env::current_exe().and_then(std::fs::canonicalize);
    this.is_ok_and(|this| std::fs::canonicalize(place).is_ok_and(|place| place == this))
}

/// `FLOCK_PYTHON`, else the active environment's `flock`, else that of the nearest `.venv` here or
/// above, else the first on `PATH`.
fn find() -> Option<PathBuf> {
    if let Some(set) = std::env::var_os("FLOCK_PYTHON").filter(|set| !set.is_empty()) {
        return Some(PathBuf::from(set));
    }
    let mut places: Vec<PathBuf> = Vec::new();
    places.extend(std::env::var_os("VIRTUAL_ENV").map(|folder| Path::new(&folder).join("bin/flock")));
    if let Ok(here) = std::env::current_dir() {
        // A folder above may be shared, such as /tmp, so another user's program isn't run.
        let found = here.ancestors().map(|folder| folder.join(".venv/bin/flock"));
        places.extend(found.filter(|place| is_ours(place)));
    }
    if let Some(path) = std::env::var_os("PATH") {
        places.extend(std::env::split_paths(&path).map(|folder| folder.join("flock")));
    }
    places.into_iter().find(|place| is_python_flock(place))
}

/// Whether only this user or root can have written `place`.
fn is_ours(place: &Path) -> bool {
    // SAFETY: `geteuid` has no conditions and can't fail.
    let me = unsafe { libc::geteuid() };
    std::fs::metadata(place).is_ok_and(|file| (file.uid() == me || file.uid() == 0) && file.mode() & 0o002 == 0)
}

/// Whether `place` is the script Python's packaging writes for `flock`, and not this program or
/// util-linux's `flock`, which locks files.
fn is_python_flock(place: &Path) -> bool {
    let mut start = Vec::new();
    let read = std::fs::File::open(place).and_then(|file| file.take(4096).read_to_end(&mut start));
    read.is_ok() && start.starts_with(b"#!") && String::from_utf8_lossy(&start).contains("flock.cli.main")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arguments_of_the_flock_that_locks_files() {
        for (first, locks) in
            [("-n", true), ("9", true), ("/tmp/q.lock", true), ("--help", false), ("models", false), ("typo", false)]
        {
            assert_eq!(locks_a_file(&[first.into()]), locks, "{first}");
        }
        assert!(!locks_a_file(&[]));
    }
}
