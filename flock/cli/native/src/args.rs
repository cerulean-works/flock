//! The commands answered here and the arguments each takes.

use std::collections::HashMap;
use std::ffi::OsString;

pub struct Command {
    pub path: &'static [&'static str],
    /// Options that take a value.
    values: &'static [&'static str],
    flags: &'static [&'static str],
    /// The fewest and most arguments besides options.
    count: (usize, usize),
}

const fn command(
    path: &'static [&'static str],
    values: &'static [&'static str],
    flags: &'static [&'static str],
    count: (usize, usize),
) -> Command {
    Command { path, values, flags, count }
}

const ANY: usize = usize::MAX;
const SCOPE: &[&str] = &["--project", "--org"];

pub const COMMANDS: &[Command] = &[
    command(&["token"], &["--host"], &[], (0, 0)),
    command(&["whoami"], &["--host"], &["--json"], (0, 0)),
    command(&["s3", "credentials"], &["--org", "--ttl", "--format", "--host"], &["--read-only"], (0, 0)),
    command(&["s3", "buckets", "list"], &["--org", "--host"], &["--json"], (0, 0)),
    command(&["s3", "buckets", "create"], &["--org", "--host"], &[], (1, ANY)),
    command(&["s3", "buckets", "delete"], &["--org", "--host"], &["--yes"], (1, ANY)),
    command(&["datasets", "list"], SCOPE, &[], (0, 1)),
    command(&["datasets", "fork"], &["--version", "--org"], &[], (2, 2)),
    command(&["datasets", "move"], &["--project", "--to-project", "--org"], &["--to-global"], (2, ANY)),
    command(&["models", "list"], SCOPE, &[], (0, 1)),
    command(&["models", "versions"], SCOPE, &[], (1, 1)),
    command(&["models", "primary"], SCOPE, &[], (1, 1)),
    command(&["models", "tag"], SCOPE, &["--move"], (2, 2)),
    command(&["models", "untag"], SCOPE, &[], (2, 2)),
    command(&["models", "move"], &["--to-project", "--project", "--org"], &["--to-global"], (2, 2)),
];

pub struct Args {
    pub path: &'static [&'static str],
    pub rest: Vec<String>,
    options: HashMap<&'static str, String>,
}

impl Args {
    pub fn value(&self, option: &str) -> Option<&str> {
        self.options.get(option).map(String::as_str)
    }

    pub fn flag(&self, option: &str) -> bool {
        self.options.contains_key(option)
    }
}

/// The command `given` is, or `None` when it's for Python: a command or option not in `COMMANDS`, one
/// given twice, an empty argument, or a value that starts with `-`.
pub fn parse(given: &[OsString]) -> Option<Args> {
    let given: Vec<&str> = given.iter().map(|arg| arg.to_str()).collect::<Option<_>>()?;
    let command = COMMANDS.iter().find(|command| given.starts_with(command.path))?;
    let mut parsed = Args { path: command.path, rest: Vec::new(), options: HashMap::new() };
    let mut left = given[command.path.len()..].iter();
    while let Some(&arg) = left.next() {
        if !arg.starts_with('-') {
            parsed.rest.push(arg.to_string());
            continue;
        }
        let (name, joined) = match arg.split_once('=') {
            Some((name, value)) => (name, Some(value)),
            None => (arg, None),
        };
        let (option, value) = if let Some(flag) = command.flags.iter().find(|flag| **flag == arg) {
            (flag, "")
        } else {
            let option = command.values.iter().find(|option| **option == name)?;
            let value = joined.or_else(|| left.next().copied())?;
            if value.is_empty() || value.starts_with('-') {
                return None;
            }
            (option, value)
        };
        if parsed.options.insert(option, value.to_string()).is_some() {
            return None;
        }
    }
    let (fewest, most) = command.count;
    let usable = parsed.rest.iter().all(|arg| !arg.is_empty()) && (fewest..=most).contains(&parsed.rest.len());
    usable.then_some(parsed)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parsed(line: &str) -> Option<Args> {
        parse(&line.split(' ').map(OsString::from).collect::<Vec<_>>())
    }

    #[test]
    fn options_go_anywhere() {
        let args = parsed("datasets fork a --org=acme b --version 3").unwrap();
        assert_eq!((args.rest.as_slice(), args.value("--org")), (&["a".into(), "b".into()][..], Some("acme")));
        assert_eq!(args.value("--version"), Some("3"));
    }

    #[test]
    fn what_isnt_understood_is_for_python() {
        for line in [
            "--help",
            "whoami --help",
            "eval run",
            "models push a b",
            "token extra",
            "whoami --json=1",
            "whoami --host",
            "whoami --host -x",
            "whoami --host a --host b",
            "models tag a",
            "models tag a -- -b",
            "datasets list --org= a",
        ] {
            assert!(parsed(line).is_none(), "{line}");
        }
    }
}
