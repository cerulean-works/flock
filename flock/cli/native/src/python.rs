//! Handing a command to Python's `flock`.

use std::ffi::OsString;
use std::io::Read;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;

/// The command that locks files, which many scripts run and which has the same name.
const LOCKING_FLOCK: &str = "/usr/bin/flock";

/// Flock's commands, `COMMANDS` in `flock.cli.main`. A file of one of these names isn't taken for a lock.
const FLOCK_COMMANDS: &[&str] = &["datasets", "eval", "login", "logout", "models", "s3", "token", "whoami"];

/// Becomes Python's `flock` with the same arguments, or the one that locks files when they are its own.
/// Returns only when there is none.
pub fn hand_over(given: &[OsString]) -> i32 {
    if locks_a_file(given) && !is_this_program(Path::new(LOCKING_FLOCK)) && Path::new(LOCKING_FLOCK).exists() {
        let error = Command::new(LOCKING_FLOCK).args(given).exec();
        eprintln!("Error: couldn't run {LOCKING_FLOCK}: {error}");
        return 1;
    }
    if let Some(set) = std::env::var_os("FLOCK_PYTHON").filter(|set| !set.is_empty()) {
        let set = Path::new(&set);
        if !set.is_absolute() || is_this_program(set) {
            eprintln!("Error: FLOCK_PYTHON is {}, which isn't the path of Python's flock.", set.display());
            return 1;
        }
    }
    let Some(python) = find() else {
        eprintln!(
            "Error: this command needs Flock's Python package. Activate the environment it's installed in, or set \
             FLOCK_PYTHON to that environment's bin/flock."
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

/// Whether the arguments are for the `flock` that locks files: its options, a file's path, a number, or
/// the name of a file that's here and a command. No command of Flock's looks like one, but a mistyped one
/// may be the name of a folder, so a folder isn't taken for a lock.
fn locks_a_file(given: &[OsString]) -> bool {
    let first = given.first().map(|arg| arg.to_string_lossy()).unwrap_or_default();
    let number = !first.is_empty() && first.bytes().all(|b| b.is_ascii_digit());
    let file = given.len() > 1 && !FLOCK_COMMANDS.contains(&&*first) && Path::new(&*first).is_file();
    number || file || first.contains('/') || (first.starts_with('-') && first != "--help")
}

fn is_this_program(place: &Path) -> bool {
    let this = std::env::current_exe().and_then(std::fs::canonicalize);
    this.is_ok_and(|this| std::fs::canonicalize(place).is_ok_and(|place| place == this))
}

/// `FLOCK_PYTHON`, else the active environment's `flock`, else the first on `PATH`. Each is a choice of
/// the user's, and only an absolute path counts: nothing is run because of the folder it's run from,
/// which may be shared.
fn find() -> Option<PathBuf> {
    if let Some(set) = std::env::var_os("FLOCK_PYTHON").filter(|set| !set.is_empty()) {
        return Some(PathBuf::from(set));
    }
    let active = std::env::var_os("VIRTUAL_ENV").map(|folder| Path::new(&folder).join("bin"));
    let path = std::env::var_os("PATH").unwrap_or_default();
    let mut places = active.into_iter().chain(std::env::split_paths(&path)).map(|folder| folder.join("flock"));
    places.find(|place| place.is_absolute() && is_python_flock(place))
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
