//! What each command asks Flock and prints: the same text as the Python command of the same name.

use std::ffi::CString;
use std::io::Write;

use serde_json::{Value, json};

use crate::api::{Api, Failure, resolve};
use crate::args::Args;
use crate::json::{dumps, text};
use crate::names::{self, Kind, Ref, segment, split_project};

/// Prints a line. When nobody reads it any more, as in `flock ... | head -1`, the command stops with
/// exit code 1, as Python's does.
macro_rules! say {
    ($($part:tt)*) => {
        if writeln!(std::io::stdout(), $($part)*).is_err() {
            std::process::exit(1);
        }
    };
}

/// How a command ended.
pub enum End {
    Done,
    /// It failed, and has said why.
    Failed,
    Error(String),
    /// It's for Python's `flock`: nothing was printed, and nothing sent that changes anything.
    Python,
}

type Ended = Result<(), Stop>;

/// Why a command stopped early.
enum Stop {
    End(End),
    Failure(Failure),
}

impl From<Failure> for Stop {
    fn from(failure: Failure) -> Stop {
        Stop::Failure(failure)
    }
}

const PYTHON: Stop = Stop::End(End::Python);

pub fn run(args: &Args) -> End {
    if args.path == ["token"] {
        let Some(found) = resolve(args.value("--host")) else { return End::Python };
        say!("{}", found.token);
        return End::Done;
    }
    let Some(mut api) = Api::new(args.value("--host")) else { return End::Python };
    let ended = match args.path {
        ["whoami"] => whoami(&mut api, args),
        ["s3", "credentials"] => s3_credentials(&mut api, args),
        ["s3", "buckets", "list"] => list_buckets(&mut api, args),
        ["s3", "buckets", _] => change_buckets(&mut api, args),
        ["datasets", "list"] => list_datasets(&mut api, args),
        ["datasets", "fork"] => fork_dataset(&mut api, args),
        ["datasets", "move"] => move_datasets(&mut api, args),
        ["models", "list"] => list_models(&mut api, args),
        ["models", "versions"] => model_versions(&mut api, args),
        ["models", "primary"] => set_primary(&mut api, args),
        ["models", "tag"] => tag_model(&mut api, args),
        ["models", "untag"] => untag_model(&mut api, args),
        ["models", "move"] => move_model(&mut api, args),
        _ => Err(PYTHON),
    };
    match ended {
        Ok(()) => End::Done,
        // Python does the whole command again, which is safe only when nothing was changed.
        Err(Stop::End(End::Python) | Stop::Failure(Failure::Strange)) if !api.wrote => End::Python,
        Err(Stop::End(End::Python) | Stop::Failure(Failure::Strange)) => End::Error(format!(
            "{} answered something this version of flock can't read. What you asked for may have been done.",
            api.credentials.host
        )),
        Err(Stop::Failure(Failure::Refused(message, _))) => End::Error(message),
        Err(Stop::End(end)) => end,
    }
}

// ---------------------------------------------------------------------- reading answers

fn field<'a>(value: &'a Value, name: &str) -> Result<&'a Value, Failure> {
    value.get(name).ok_or(Failure::Strange)
}

/// A field as Python prints it in a sentence.
fn shown(value: &Value, name: &str) -> Result<String, Failure> {
    text(field(value, name)?).ok_or(Failure::Strange)
}

fn string<'a>(value: &'a Value, name: &str) -> Result<&'a str, Failure> {
    field(value, name)?.as_str().ok_or(Failure::Strange)
}

fn number(value: &Value, name: &str) -> Result<f64, Failure> {
    field(value, name)?.as_f64().ok_or(Failure::Strange)
}

fn items<'a>(value: &'a Value, name: &str) -> Result<&'a Vec<Value>, Failure> {
    field(value, name)?.as_array().ok_or(Failure::Strange)
}

/// Whether Python takes a field as true.
fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(items) => !items.is_empty(),
    }
}

/// A time on this machine's clock, or in UTC, by C's `strftime`, which Python's `time` calls too.
fn date(seconds: f64, format: &str, utc: bool) -> String {
    let format = CString::new(format).expect("a format has no null byte");
    let seconds = seconds as libc::time_t;
    let mut out = [0u8; 64];
    // SAFETY: this program has one thread, so the time each call returns stays valid while it's read,
    // and `strftime` writes at most `out.len()` bytes.
    let length = unsafe {
        let time = if utc { libc::gmtime(&seconds) } else { libc::localtime(&seconds) };
        if time.is_null() {
            return String::new();
        }
        libc::strftime(out.as_mut_ptr().cast(), out.len(), format.as_ptr(), time)
    };
    String::from_utf8_lossy(&out[..length]).into_owned()
}

/// Bytes for people: `512 B`, `3.1 MB`, `4.2 GB`.
fn human(mut size: f64) -> String {
    for unit in ["B", "KB", "MB", "GB"] {
        if size < 1000.0 {
            return if unit == "B" { format!("{size:.0} B") } else { format!("{size:.1} {unit}") };
        }
        size /= 1000.0;
    }
    format!("{size:.1} TB")
}

// ---------------------------------------------------------------------- the account

fn whoami(api: &mut Api, args: &Args) -> Ended {
    let (status, me) = api.send("GET", "me", &[], None)?;
    let mut me = me.ok_or(Failure::Strange)?;
    let host = api.credentials.host.clone();
    if status != 200 {
        // Python words a wandb key's refusal and other failures.
        if status != 401 || me["error"].as_str().is_none_or(|reason| reason.starts_with("wandb keys")) {
            return Err(PYTHON);
        }
        let from = if api.credentials.source == "file" { "flock login" } else { "FLOCK_TOKEN" };
        return Err(Stop::End(End::Error(format!(
            "{host} refused the credential from {from}. It was revoked or has expired. Run flock login."
        ))));
    }
    if args.flag("--json") {
        let profile = me.as_object_mut().ok_or(Failure::Strange)?;
        profile.insert("host".to_string(), json!(host));
        profile.insert("source".to_string(), json!(api.credentials.source));
        say!("{}", dumps(&me, true));
        return Ok(());
    }
    let mut out = format!("{} <{}>\n  Server: {host}\n", shown(&me, "name")?, shown(&me, "email")?);
    let none = Vec::new();
    let orgs = if me.get("orgs").is_some() { items(&me, "orgs")? } else { &none };
    if orgs.is_empty() {
        out.push_str("  Orgs:   none\n");
    }
    for (index, org) in orgs.iter().enumerate() {
        out.push_str(if index == 0 { "  Orgs:   " } else { "          " });
        let default = if org["name"] == me["default_org"] { ", default" } else { "" };
        let (title, name, role) = (shown(org, "display_name")?, shown(org, "name")?, shown(org, "role")?);
        out.push_str(&format!("{title} ({name}), {role}{default}\n"));
    }
    say!("{out}  From:   {}", api.credentials.from);
    Ok(())
}

// ---------------------------------------------------------------------- S3

/// Seconds in `90s`, `8h` or `7d`. `None` for anything unusual, which Python reads or refuses.
fn duration(text: &str) -> Option<f64> {
    let (amount, unit) = match text.as_bytes().last()? {
        b's' => (&text[..text.len() - 1], 1.0),
        b'm' => (&text[..text.len() - 1], 60.0),
        b'h' => (&text[..text.len() - 1], 3600.0),
        b'd' => (&text[..text.len() - 1], 86400.0),
        _ => (text, 1.0),
    };
    let whole = (1..=9).contains(&amount.len()) && amount.bytes().all(|b| b.is_ascii_digit());
    let amount: f64 = amount.parse().ok().filter(|_| whole)?;
    (amount > 0.0).then_some(amount * unit)
}

fn s3_credentials(api: &mut Api, args: &Args) -> Ended {
    let format = args.value("--format").unwrap_or("env");
    if !["env", "json", "process"].contains(&format) {
        return Err(PYTHON);
    }
    let mut body = json!({"read_only": args.flag("--read-only")});
    if let Some(org) = args.value("--org") {
        body["org"] = json!(org);
    }
    if let Some(ttl) = args.value("--ttl") {
        body["ttl"] = json!(duration(ttl).ok_or(PYTHON)?);
    }
    let key = api.call("POST", "s3/credentials", &[], Some(&body), &[200])?;
    let (id, secret) = (string(&key, "access_key_id")?, string(&key, "secret_access_key")?);
    let (endpoint, region) = (string(&key, "endpoint")?, string(&key, "region")?);
    let expires = number(&key, "expires_at")?;
    match format {
        "json" => say!("{}", dumps(&key, true)),
        "process" => {
            // Python's `datetime` rounds to a microsecond first, which may be the next second.
            let micros = (expires.fract() * 1e6).round_ties_even();
            let expires = if micros >= 1e6 { expires.trunc() + 1.0 } else { expires };
            let answer = json!({
                "Version": 1,
                "AccessKeyId": id,
                "SecretAccessKey": secret,
                "Expiration": date(expires, "%Y-%m-%dT%H:%M:%SZ", true),
            });
            say!("{}", dumps(&answer, false));
        }
        _ => {
            let until = date(expires, "%Y-%m-%d %H:%M:%S %Z", false);
            say!("# Flock S3 key for {}, valid until {until}", string(&key, "org")?);
            for (name, value) in [
                ("AWS_ACCESS_KEY_ID", id),
                ("AWS_SECRET_ACCESS_KEY", secret),
                ("AWS_ENDPOINT_URL", endpoint),
                ("AWS_ENDPOINT_URL_S3", endpoint),
                ("AWS_REGION", region),
                ("AWS_DEFAULT_REGION", region),
            ] {
                say!("export {name}={}", quote(value));
            }
        }
    }
    Ok(())
}

/// A word for a shell, as `shlex.quote` writes it.
fn quote(word: &str) -> String {
    let plain = |b: u8| b.is_ascii_alphanumeric() || b"_@%+=:,./-".contains(&b);
    if !word.is_empty() && word.bytes().all(plain) {
        return word.to_string();
    }
    format!("'{}'", word.replace('\'', "'\"'\"'"))
}

fn list_buckets(api: &mut Api, args: &Args) -> Ended {
    let org = api.org(args.value("--org"))?;
    let answer = api.call("GET", &format!("orgs/{}/buckets", segment(&org).ok_or(PYTHON)?), &[], None, &[200])?;
    let buckets = items(&answer, "buckets")?;
    if args.flag("--json") {
        say!("{}", dumps(&answer["buckets"], true));
        return Ok(());
    }
    if buckets.is_empty() {
        say!("No buckets yet. Create one with: flock s3 buckets create NAME");
        return Ok(());
    }
    let mut out = String::new();
    for bucket in buckets {
        let (name, created) = (shown(bucket, "name")?, date(number(bucket, "created_at")?, "%Y-%m-%d", false));
        out.push_str(&format!("{name}\tcreated {created}"));
        if truthy(&bucket["managed"]) {
            out.push_str(", managed by Flock\n");
        } else if field(bucket, "created_by")?.is_null() {
            out.push_str(" by a deleted user\n");
        } else {
            out.push_str(&format!(" by {}\n", shown(&bucket["created_by"], "email")?));
        }
    }
    say!("{}", out.strip_suffix('\n').unwrap_or(&out));
    Ok(())
}

fn change_buckets(api: &mut Api, args: &Args) -> Ended {
    let create = args.path[2] == "create";
    if !create && !args.flag("--yes") {
        return Err(PYTHON); // it asks first
    }
    let segments: Option<Vec<String>> = args.rest.iter().map(|name| segment(name)).collect();
    let segments = segments.ok_or(PYTHON)?;
    let verb = if create { "create" } else { "delete" };
    for (name, escaped) in args.rest.iter().zip(&segments) {
        let mut change = || {
            let org = api.org(args.value("--org"))?;
            let route = format!("orgs/{}/buckets", segment(&org).ok_or(Failure::Strange)?);
            if create {
                api.call("POST", &route, &[], Some(&json!({"name": name})), &[201])
            } else {
                api.call("DELETE", &format!("{route}/{escaped}"), &[], None, &[204])
            }
        };
        match change() {
            Ok(_) if create => say!("✓ Created {name}: s3://{name}"),
            Ok(_) => say!("✓ Deleted {name}; it's being emptied and removed in the background."),
            Err(Failure::Refused(message, _)) => {
                return Err(Stop::End(End::Error(format!("Couldn't {verb} {name}: {message}"))));
            }
            Err(failure) => return Err(failure.into()),
        }
    }
    Ok(())
}

// ---------------------------------------------------------------------- datasets

/// The org and project that `--org` and `--project` name.
fn scope(api: &mut Api, args: &Args) -> Result<(String, Option<String>), Stop> {
    let (org, project) = match args.value("--project") {
        Some(project) => {
            let (org, project) = split_project(project, args.value("--org")).ok_or(PYTHON)?;
            (org, Some(project))
        }
        None => (args.value("--org").map(String::from), None),
    };
    Ok((api.org(org.as_deref())?, project))
}

/// Every page of a folder joined into the first, under each of `keys`. With `ask_org`, the default org is
/// asked for again before each page, as Python does for datasets.
fn pages(api: &mut Api, route: &str, params: &[(&str, &str)], keys: &[&str], ask_org: bool) -> Result<Value, Failure> {
    let mut found = api.call("GET", route, params, None, &[200])?;
    while found.get("kind").is_none_or(|kind| kind == "folder") && found.get("cursor").is_some_and(|c| !c.is_null()) {
        let cursor = shown(&found, "cursor")?;
        if ask_org {
            api.org(None)?;
        }
        let mut page = api.call("GET", route, &[params, &[("cursor", &cursor)]].concat(), None, &[200])?;
        for key in keys {
            let more = items(&page, key)?.clone();
            found[key].as_array_mut().ok_or(Failure::Strange)?.extend(more);
        }
        found["cursor"] = page["cursor"].take();
    }
    Ok(found)
}

fn list_datasets(api: &mut Api, args: &Args) -> Ended {
    let path = args.rest.first().map_or("", |path| path.trim_matches('/'));
    let (org, project) = scope(api, args)?;
    let route = format!("orgs/{}/datasets/at", segment(&org).ok_or(PYTHON)?);
    let mut params = vec![("path", path)];
    params.extend(project.as_deref().map(|project| ("project", project)));
    let names_org = args.value("--org").is_some() || args.value("--project").is_some_and(|p| p.contains('/'));
    let found = pages(api, &route, &params, &["datasets", "folders"], !names_org)?;
    if field(&found, "kind")? == "dataset" {
        say!("{} is a dataset, at version {}.", shown(&found, "path")?, shown(&found, "version")?);
        return Ok(());
    }
    let mut out = String::new();
    for folder in items(&found, "folders")? {
        out.push_str(&format!("{}/\n", shown(folder, "path")?));
    }
    for dataset in items(&found, "datasets")? {
        out.push_str(&format!("{}\tversion {}\n", shown(dataset, "path")?, shown(dataset, "version")?));
    }
    if out.is_empty() {
        let place = match (path, args.value("--project")) {
            ("", Some(project)) => format!("{project}'s datasets"),
            ("", None) => "flock-datasets".to_string(),
            (path, _) => path.to_string(),
        };
        out = format!("{place} has no datasets yet. Import one with: flock datasets import REPO DEST\n");
    }
    say!("{}", out.strip_suffix('\n').unwrap_or(&out));
    Ok(())
}

/// A refusal with the command to run instead after it, when Flock gives one.
fn with_command(failure: Failure, before: &str) -> Failure {
    match failure {
        Failure::Refused(message, body) => match body["command"].as_str().filter(|command| !command.is_empty()) {
            Some(command) => Failure::Refused(format!("{message}\n{before}{command}"), Value::Null),
            None => Failure::Refused(message, body),
        },
        Failure::Strange => Failure::Strange,
    }
}

fn fork_dataset(api: &mut Api, args: &Args) -> Ended {
    let (from, to) = (&args.rest[0], &args.rest[1]);
    let org = api.org(args.value("--org"))?;
    let route = format!("orgs/{}/datasets/fork", segment(&org).ok_or(PYTHON)?);
    let version = args.value("--version");
    let body = json!({"path": from.trim_matches('/'), "to": to.trim_matches('/'), "version": version});
    let made = api
        .call("POST", &route, &[], Some(&body), &[200, 201, 202])
        .map_err(|failure| with_command(failure, "Run instead: "))?;
    let version = shown(field(&made, "source")?, "version")?;
    say!("✓ Forked {from} at version {version} to {}", shown(&made, "path")?);
    Ok(())
}

fn move_datasets(api: &mut Api, args: &Args) -> Ended {
    let (to, paths) = args.rest.split_last().ok_or(PYTHON)?;
    let mut org = args.value("--org").map(String::from);
    let mut project = None;
    if let Some(given) = args.value("--project") {
        let (owner, name) = split_project(given, org.as_deref()).ok_or(PYTHON)?;
        if name.contains('/') {
            return Err(PYTHON); // it refuses a name in three parts here
        }
        (org, project) = (owner, Some(name));
    }
    let paths: Vec<&str> = paths.iter().map(|path| path.trim_matches('/')).collect();
    let mut body = json!({"paths": paths, "to": to.trim_matches('/')});
    match (args.value("--to-project"), args.flag("--to-global")) {
        (Some(_), true) => return Err(PYTHON),
        (Some(given), false) => {
            let (owner, name) = split_project(given, org.as_deref()).ok_or(PYTHON)?;
            body["to_project"] = json!(name);
            org = org.or(owner);
        }
        (None, true) => body["to_project"] = Value::Null,
        (None, false) => {}
    }
    let org = api.org(org.as_deref()).map_err(|failure| with_command(failure, ""))?;
    let route = format!("orgs/{}/datasets/move", segment(&org).ok_or(PYTHON)?);
    let params: Vec<_> = project.as_deref().map(|project| ("project", project)).into_iter().collect();
    let answer = api.call("POST", &route, &params, Some(&body), &[200]).map_err(|failure| with_command(failure, ""))?;
    let mut failed = false;
    for result in items(&answer, "results")? {
        let path = shown(result, "path")?;
        if truthy(&result["moved"]) {
            say!("✓ Moved {path} to {}", shown(result, "to")?);
        } else {
            failed = true;
            complain!("✗ {path}: {}", shown(result, "error")?);
        }
    }
    if failed { Err(Stop::End(End::Failed)) } else { Ok(()) }
}

// ---------------------------------------------------------------------- models

/// A model whose org is known, and how to call its routes.
struct Model {
    org: String,
    project: Option<String>,
    name: String,
    version: Option<String>,
}

impl Model {
    fn find(api: &mut Api, args: &Args, kind: Kind) -> Result<Model, Stop> {
        let found = Ref::parse(&args.rest[0], kind, args.value("--project"), args.value("--org")).ok_or(PYTHON)?;
        let org = api.org(found.org.as_deref())?;
        Ok(Model { org, project: found.project, name: found.name, version: found.version })
    }

    fn label(&self) -> String {
        names::model(&self.org, self.project.as_deref(), &self.name)
    }

    fn call(
        &self,
        api: &mut Api,
        method: &str,
        operation: &str,
        params: &[(&str, &str)],
        body: Option<&Value>,
    ) -> Result<Value, Stop> {
        let name: Option<Vec<String>> = self.name.split('/').map(segment).collect();
        let mut route =
            format!("orgs/{}/models/{}/-", segment(&self.org).ok_or(PYTHON)?, name.ok_or(PYTHON)?.join("/"));
        if !operation.is_empty() {
            route.push_str(&format!("/{operation}"));
        }
        let mut query: Vec<_> = self.project.as_deref().map(|project| ("project", project)).into_iter().collect();
        query.extend(params);
        let ok = if method == "DELETE" { 204 } else { 200 };
        Ok(api.call(method, &route, &query, body, &[ok])?)
    }

    fn resolve(&self, api: &mut Api, version: Option<&str>) -> Result<Value, Stop> {
        let params: Vec<_> = version.map(|version| ("ref", version)).into_iter().collect();
        self.call(api, "GET", "resolve", &params, None)
    }
}

/// The model a version's answer names, as people write it.
fn model_of(version: &Value) -> Result<String, Failure> {
    // A server before 022 answers no `org`, and only global `org/name` models.
    let model = string(version, "model")?;
    let (owner, rest) = model.split_once('/').unwrap_or((model, ""));
    let given = |name: &str, other| version[name].as_str().filter(|text| !text.is_empty()).unwrap_or(other);
    Ok(names::model(given("org", owner), version["project"].as_str(), given("name", rest)))
}

fn list_models(api: &mut Api, args: &Args) -> Ended {
    let folder = if args.rest.is_empty() {
        let (org, project) = scope(api, args)?;
        Model { org, project, name: String::new(), version: None }
    } else {
        Model::find(api, args, Kind::Folder)?
    };
    let mut params = vec![("folder", folder.name.as_str())];
    params.extend(folder.project.as_deref().map(|project| ("project", project)));
    let route = format!("orgs/{}/models", segment(&folder.org).ok_or(PYTHON)?);
    let found = pages(api, &route, &params, &["models", "folders"], false)?;
    let place = match &folder.project {
        None => format!("{}/", folder.org),
        Some(project) => format!("{project}:"),
    };
    if field(&found, "kind")? == "model" {
        say!("{place}{} is a model. Its versions: flock models versions REF", shown(&found, "name")?);
        return Ok(());
    }
    let mut out = String::new();
    for model in items(&found, "models")? {
        out.push_str(&shown(model, "model")?);
        if field(model, "latest")?.is_null() {
            out.push_str("\tno versions\n");
            continue;
        }
        let size = if field(model, "size")?.is_null() { 0.0 } else { number(model, "size")? };
        let (latest, primary) = (shown(model, "latest")?, shown(model, "primary")?);
        out.push_str(&format!("\tlatest {latest}, primary {primary} ({})\n", human(size)));
    }
    for sub in items(&found, "folders")? {
        let count = shown(sub, "models")?;
        let plural = if count == "1" { "" } else { "s" };
        out.push_str(&format!("{place}{}/\t{count} model{plural}\n", shown(sub, "path")?));
    }
    if out.is_empty() {
        out.push_str("No models yet. Push one with: flock models push DIR ORG/PATH\n");
    }
    say!("{}", out.strip_suffix('\n').unwrap_or(&out));
    Ok(())
}

fn model_versions(api: &mut Api, args: &Args) -> Ended {
    let model = Model::find(api, args, Kind::Model)?;
    let mut out = String::new();
    let mut before: Option<String> = None;
    loop {
        let params: Vec<_> = before.as_deref().map(|cursor| ("before", cursor)).into_iter().collect();
        let page = model.call(api, "GET", "versions", &params, None)?;
        for version in items(&page, "versions")? {
            let or_zero = |name: &str| if version[name].is_null() { Ok(0.0) } else { number(version, name) };
            let mut tags = Vec::new();
            for tag in version["tags"].as_array().into_iter().flatten() {
                tags.push(text(tag).ok_or(Failure::Strange)?);
            }
            let cells = [
                format!("@{}", shown(version, "number")?),
                if truthy(&version["primary"]) { "primary".to_string() } else { String::new() },
                tags.join(", "),
                if version["step"].is_null() { String::new() } else { format!("step {}", shown(version, "step")?) },
                human(or_zero("total_bytes")?),
                date(or_zero("created_at")?, "%Y-%m-%d %H:%M", false),
            ];
            out.push_str(&format!("{}\n", cells.join("\t")));
        }
        if page["cursor"].is_null() {
            break;
        }
        before = Some(shown(&page, "cursor")?);
    }
    if out.is_empty() {
        out = format!("{} has no versions.\n", model.label());
    }
    say!("{}", out.strip_suffix('\n').unwrap_or(&out));
    Ok(())
}

fn set_primary(api: &mut Api, args: &Args) -> Ended {
    let model = Model::find(api, args, Kind::Version)?;
    if model.version.is_none() {
        return Err(PYTHON);
    }
    let found = model.resolve(api, model.version.as_deref())?;
    let body = json!({"version": field(&found, "number")?});
    let version = model.call(api, "PUT", "primary", &[], Some(&body))?;
    let name = model_of(&version)?;
    say!("✓ {name}@{} is the primary version of {name}.", shown(&version, "number")?);
    Ok(())
}

fn tag_model(api: &mut Api, args: &Args) -> Ended {
    let tag = segment(&args.rest[1]).ok_or(PYTHON)?;
    let model = Model::find(api, args, Kind::Version)?;
    let found = model.resolve(api, model.version.as_deref())?;
    let body = json!({"version": field(&found, "number")?, "move": args.flag("--move")});
    model.call(api, "PUT", &format!("tags/{tag}"), &[], Some(&body))?;
    let version = model.resolve(api, Some(&shown(&found, "number")?))?;
    say!("✓ Tagged {}@{} {}.", model_of(&version)?, shown(&version, "number")?, args.rest[1]);
    Ok(())
}

fn untag_model(api: &mut Api, args: &Args) -> Ended {
    let tag = segment(&args.rest[1]).ok_or(PYTHON)?;
    let model = Model::find(api, args, Kind::Model)?;
    model.call(api, "DELETE", &format!("tags/{tag}"), &[], None)?;
    say!("✓ Removed the tag {} from {}.", args.rest[1], model.label());
    Ok(())
}

fn move_model(api: &mut Api, args: &Args) -> Ended {
    let to = &args.rest[1];
    if !names::is_path(to) || (args.flag("--to-project") && args.flag("--to-global")) {
        return Err(PYTHON);
    }
    let model = Model::find(api, args, Kind::Model)?;
    let mut body = json!({"name": to});
    if args.flag("--to-global") {
        body["project"] = Value::Null;
    } else if let Some(project) = args.value("--to-project") {
        body["project"] = json!(split_project(project, Some(&model.org)).ok_or(PYTHON)?.1);
    }
    let moved = model.call(api, "PATCH", "", &[], Some(&body))?;
    say!("✓ Moved {} to {}.", model.label(), shown(&moved, "model")?);
    Ok(())
}
