//! The saved sign-in, as `flock.cli.credentials` finds it, and calls to Flock's API with it.

use std::io::Read;
use std::path::PathBuf;
use std::time::Duration;

use serde_json::Value;

use crate::json::truthy;
use crate::names::escape;

/// How long to wait after `failures` failures in a row, or `None` once the time is up. Waits double from 1 to 8 seconds, each cut at random by up to half, so that readers stopped together don't return together. This is Python's `pause` with `PATIENCE = 15`.
fn wait(failures: u32) -> Option<f64> {
    const WAITS: [u64; 4] = [1, 2, 4, 8];
    let index = usize::try_from(failures.checked_sub(1)?).ok()?;
    let full = *WAITS.get(index)? as f64;
    Some(full * (0.5 + chance() * 0.5))
}

/// A number from 0 to 1.
fn chance() -> f64 {
    let mut bytes = [0u8; 8];
    let number = std::fs::File::open("/dev/urandom")
        .and_then(|mut file| file.read_exact(&mut bytes))
        .map(|()| u64::from_le_bytes(bytes))
        .unwrap_or_else(|_| {
            let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH);
            now.map_or(0, |since| since.as_nanos() as u64) ^ u64::from(std::process::id())
        });
    (number >> 11) as f64 / (1u64 << 53) as f64
}

/// Whether Python's `_Api.call` sends the request again after it: a lost or refused connection, or a timeout.
fn retryable(error: &ureq::Error) -> bool {
    matches!(
        error,
        ureq::Error::ConnectionFailed
            | ureq::Error::HostNotFound
            | ureq::Error::Io(_)
            | ureq::Error::Protocol(_)
            | ureq::Error::Timeout(_)
            | ureq::Error::Tls(_)
            | ureq::Error::Rustls(_)
            | ureq::Error::LargeResponseHeader(_, _)
    )
}

/// Reads a body to the end, trying again when a signal interrupts a read, and keeps what arrived before a failed read.
fn read_body(mut reader: impl Read) -> (Vec<u8>, Option<ureq::Error>) {
    let mut bytes = Vec::new();
    let mut buffer = [0u8; 8192];
    loop {
        match reader.read(&mut buffer) {
            Ok(0) => return (bytes, None),
            Ok(read) => bytes.extend_from_slice(&buffer[..read]),
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {}
            Err(error) => return (bytes, Some(ureq::Error::from(error))),
        }
    }
}

/// Whether the answer says its body is gzip, as Python's decoder reads the header.
fn gzipped(headers: &ureq::http::HeaderMap) -> bool {
    headers.get_all("content-encoding").iter().any(|value| {
        value.to_str().is_ok_and(|text| text.split(',').any(|encoding| encoding.trim().eq_ignore_ascii_case("gzip")))
    })
}

/// A gzip answer decoded, or what it decoded to before its stream ended early. Python's decoder stops after the first member and refuses a body whose first bytes aren't gzip.
fn gunzip(raw: &[u8]) -> Result<Vec<u8>, std::io::Error> {
    if raw.is_empty() {
        return Ok(Vec::new());
    }
    if !raw.starts_with(&[0x1f, 0x8b][..raw.len().min(2)]) {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "invalid gzip header"));
    }
    let mut reader = flate2::read::GzDecoder::new(raw);
    let mut bytes = Vec::new();
    let mut buffer = [0u8; 8192];
    loop {
        match reader.read(&mut buffer) {
            Ok(0) => return Ok(bytes),
            Ok(read) => bytes.extend_from_slice(&buffer[..read]),
            Err(error) if error.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(bytes),
            Err(error) => return Err(error),
        }
    }
}

/// What changes how httpx connects, so Python makes those calls.
const HTTPX_SETTINGS: &[&str] = &[
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
];

/// Whether System Settings on a Mac names a proxy, which Python uses too.
fn mac_proxy() -> bool {
    cfg!(target_os = "macos")
        && std::process::Command::new("/usr/sbin/scutil").arg("--proxy").output().map_or(true, |found| {
            let text = String::from_utf8_lossy(&found.stdout);
            text.contains("HTTPEnable : 1") || text.contains("HTTPSEnable : 1")
        })
}

pub struct Credentials {
    pub host: String,
    pub token: String,
    /// Where it came from, as `flock whoami` says it.
    pub from: String,
    /// The same, in a word.
    pub source: &'static str,
}

/// An environment variable that's set to something.
fn env(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|value| !value.is_empty())
}

fn credentials_path() -> Option<PathBuf> {
    let folder = match (env("FLOCK_CONFIG_DIR"), env("XDG_CONFIG_HOME")) {
        (Some(folder), _) => folder,
        (None, Some(folder)) => format!("{folder}/flock"),
        (None, None) => format!("{}/.config/flock", env("HOME")?),
    };
    // A `~` or an odd path is left to Python's own rules.
    let plain = folder.starts_with('/') && !folder.contains("//") && !folder.contains("/./") && !folder.ends_with('/');
    plain.then(|| PathBuf::from(folder).join("credentials.json"))
}

/// `host` as a URL without a trailing slash. `None` for anything but a plain one.
fn normalize_host(host: &str) -> Option<String> {
    let host = host.trim_end_matches('/');
    let host = if host.contains("://") { host.to_string() } else { format!("https://{host}") };
    let rest = host.strip_prefix("https://").or(host.strip_prefix("http://"))?;
    let plain = !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_alphanumeric() || b"-._:/[]".contains(&b));
    plain.then_some(host)
}

/// The credential to use, or `None` when there's none or Python should look: it says what's wrong.
pub fn resolve(host: Option<&str>) -> Option<Credentials> {
    let unreadable = |name: &&str| std::env::var_os(name).is_some_and(|value| value.to_str().is_none());
    if ["FLOCK_TOKEN", "FLOCK_HOST", "FLOCK_CONFIG_DIR", "XDG_CONFIG_HOME"].iter().any(unreadable) {
        return None;
    }
    let wanted = match host.map(String::from).or_else(|| env("FLOCK_HOST")) {
        Some(host) => Some(normalize_host(&host)?),
        None => None,
    };
    let found = if let Some(token) = env("FLOCK_TOKEN") {
        let host = wanted.unwrap_or_else(|| "https://flock-api.cerulean.works".to_string());
        Credentials { host, token, from: "FLOCK_TOKEN".to_string(), source: "env" }
    } else {
        let path = credentials_path()?;
        let saved: Value = serde_json::from_str(&std::fs::read_to_string(&path).ok()?).ok()?;
        let host = normalize_host(saved["host"].as_str()?)?;
        if wanted.is_some_and(|wanted| wanted != host) {
            return None;
        }
        let from = format!("flock login ({})", path.display());
        Credentials { host, token: saved["token"].as_str()?.to_string(), from, source: "file" }
    };
    // What a header can hold. Python says so without printing the token.
    (!found.token.is_empty() && found.token.bytes().all(|b| b.is_ascii_graphic())).then_some(found)
}

pub enum Failure {
    /// Flock refused or can't be reached: why, and its answer.
    Refused(String, Value),
    /// An answer this program doesn't know.
    Strange,
}

/// Why one try failed.
enum TryError {
    /// The connection or the HTTP exchange failed.
    Http(ureq::Error),
    /// The gzip answer couldn't be read.
    Gzip(std::io::Error),
}

pub struct Api {
    pub credentials: Credentials,
    agent: ureq::Agent,
    /// Whether anything but a read was sent, so that a command isn't run again by Python.
    pub wrote: bool,
}

impl Api {
    pub fn new(host: Option<&str>) -> Option<Api> {
        if HTTPX_SETTINGS.iter().any(|name| env(name).is_some()) || mac_proxy() {
            return None;
        }
        let limit = Some(Duration::from_secs(30));
        let config = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0)
            .max_redirects_will_error(false)
            .proxy(None)
            .max_response_header_size(100 * 1024)
            .accept_encoding("gzip")
            .max_idle_age(Duration::from_secs(2))
            .timeout_resolve(limit)
            .timeout_connect(limit)
            .timeout_send_request(limit)
            .timeout_send_body(limit)
            .timeout_per_read(limit)
            .build();
        Some(Api { credentials: resolve(host)?, agent: config.into(), wrote: false })
    }

    /// Sends a request; returns the status and the answer, null when it's empty and `None` when it isn't JSON. A GET and the key request are sent again when Flock or its proxy is briefly away.
    pub fn send(
        &mut self,
        method: &str,
        route: &str,
        params: &[(&str, &str)],
        body: Option<&Value>,
    ) -> Result<(u16, Option<Value>), Failure> {
        self.send_with(method, route, params, body, true)
    }

    /// Sends a request once, as Python's `flock whoami` does.
    pub fn send_once(
        &mut self,
        method: &str,
        route: &str,
        params: &[(&str, &str)],
        body: Option<&Value>,
    ) -> Result<(u16, Option<Value>), Failure> {
        self.send_with(method, route, params, body, false)
    }

    fn send_with(
        &mut self,
        method: &str,
        route: &str,
        params: &[(&str, &str)],
        body: Option<&Value>,
        again: bool,
    ) -> Result<(u16, Option<Value>), Failure> {
        self.wrote |= method != "GET";
        let host = &self.credentials.host;
        let query: Vec<String> = params.iter().map(|(name, value)| format!("{name}={}", escape(value))).collect();
        let mark = if query.is_empty() { "" } else { "?" };
        let url = format!("{host}/api/v1/{route}{mark}{}", query.join("&"));
        // Python sends a GET and the key request again: neither changes anything.
        let repeat = again && (method == "GET" || (method == "POST" && route == "s3/credentials"));
        let unreachable = |error: ureq::Error| Failure::Refused(format!("Couldn't reach {host}: {error}"), Value::Null);
        let mut failures = 1u32;
        loop {
            let pause = repeat.then(|| wait(failures)).flatten();
            let attempt = || -> Result<(u16, Option<Value>), TryError> {
                let request = ureq::http::Request::builder()
                    .method(method)
                    .uri(&url)
                    .header("Authorization", format!("Bearer {}", self.credentials.token));
                let answered = match body {
                    Some(body) => request
                        .header("Content-Type", "application/json")
                        .body(body.to_string())
                        .map_err(ureq::Error::from)
                        .and_then(|request| self.agent.run(request)),
                    None => request.body(()).map_err(ureq::Error::from).and_then(|request| self.agent.run(request)),
                };
                let mut answer = answered.map_err(TryError::Http)?;
                let status = answer.status().as_u16();
                let gzip = gzipped(answer.headers());
                let (raw, lost) = read_body(answer.body_mut().with_config().limit(u64::MAX).reader());
                let bytes = if gzip {
                    match gunzip(&raw) {
                        Ok(bytes) => {
                            if let Some(error) = lost {
                                return Err(TryError::Http(error));
                            }
                            bytes
                        }
                        Err(error) => return Err(TryError::Gzip(error)),
                    }
                } else {
                    if let Some(error) = lost {
                        return Err(TryError::Http(error));
                    }
                    raw
                };
                let bytes = bytes.strip_prefix(&[0xef, 0xbb, 0xbf][..]).unwrap_or(&bytes);
                let read = if bytes.is_empty() { Some(Value::Null) } else { serde_json::from_slice(bytes).ok() };
                Ok((status, read))
            };
            match attempt() {
                Ok((status, read)) => {
                    let reason = read.as_ref().is_some_and(|answer| answer.get("error").is_some_and(truthy));
                    if let Some(pause) = pause.filter(|_| !reason && (502..=504).contains(&status)) {
                        std::thread::sleep(Duration::from_secs_f64(pause));
                        failures += 1;
                        continue;
                    }
                    return Ok((status, read));
                }
                Err(TryError::Http(error)) => {
                    if let Some(pause) = pause.filter(|_| retryable(&error)) {
                        std::thread::sleep(Duration::from_secs_f64(pause));
                        failures += 1;
                        continue;
                    }
                    return Err(unreachable(error));
                }
                Err(TryError::Gzip(error)) => {
                    return Err(Failure::Refused(
                        format!("Couldn't reach {host}: gzip decompression failed: {error}"),
                        Value::Null,
                    ));
                }
            }
        }
    }

    /// Sends a request that Flock should answer with one of the statuses `ok`, and returns the answer.
    pub fn call(
        &mut self,
        method: &str,
        route: &str,
        params: &[(&str, &str)],
        body: Option<&Value>,
        ok: &[u16],
    ) -> Result<Value, Failure> {
        let (status, answer) = self.send(method, route, params, body)?;
        if ok.contains(&status) {
            return answer.ok_or(Failure::Strange);
        }
        let answer = answer.unwrap_or(Value::Null);
        let host = &self.credentials.host;
        let reason = answer["error"].as_str();
        let message = match (status, reason.filter(|reason| !reason.is_empty())) {
            (401, _) => {
                format!("{host} refused your credential ({}): run flock login", reason.unwrap_or("None"))
            }
            (_, Some(reason)) => reason.to_string(),
            (status, None) => format!("{host} answered {status}"),
        };
        Err(Failure::Refused(message, answer))
    }

    /// The org to use: the one given, else the user's default.
    pub fn org(&mut self, given: Option<&str>) -> Result<String, Failure> {
        if let Some(org) = given {
            return Ok(org.to_string());
        }
        let me = self.call("GET", "me", &[], None, &[200])?;
        match me.as_object().ok_or(Failure::Strange)?.get("default_org") {
            Some(Value::String(org)) => Ok(org.clone()),
            None | Some(Value::Null) => {
                Err(Failure::Refused("You don't belong to any organization.".to_string(), Value::Null))
            }
            _ => Err(Failure::Strange),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn waits_double_from_one_to_eight_and_stop() {
        for (failures, full) in [(1, 1.0), (2, 2.0), (3, 4.0), (4, 8.0)] {
            for _ in 0..20 {
                let waited = wait(failures).expect("a wait");
                assert!((full * 0.5..=full).contains(&waited), "{failures}: {waited}");
            }
        }
        assert_eq!(wait(0), None);
        assert_eq!(wait(5), None);
    }

    #[test]
    fn a_read_interrupted_is_tried_again() {
        struct Interrupted(u8);
        impl Read for Interrupted {
            fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
                self.0 += 1;
                match self.0 {
                    1 => Err(std::io::ErrorKind::Interrupted.into()),
                    2 => {
                        buf[0] = b'x';
                        Ok(1)
                    }
                    _ => Ok(0),
                }
            }
        }
        let (bytes, error) = read_body(Interrupted(0));
        assert_eq!(bytes, b"x");
        assert!(error.is_none());
    }

    #[test]
    fn gzip_is_read_or_refused_as_in_python() {
        use std::io::Write;
        let mut encoder = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
        encoder.write_all(b"{\"buckets\": []}").unwrap();
        let compressed = encoder.finish().unwrap();
        assert_eq!(gunzip(&compressed).unwrap(), b"{\"buckets\": []}");
        assert!(gunzip(&compressed[..compressed.len() / 2]).is_ok());
        assert_eq!(gunzip(&compressed[..compressed.len() - 2]).unwrap(), b"{\"buckets\": []}");
        assert_eq!(gunzip(&[&compressed[..], b"junk"].concat()).unwrap(), b"{\"buckets\": []}");
        assert_eq!(gunzip(&[&compressed[..], &compressed[..]].concat()).unwrap(), b"{\"buckets\": []}");
        assert_eq!(gunzip(b"\x1f").unwrap(), b"");
        assert_eq!(gunzip(b"\x1f\x8b").unwrap(), b"");
        assert_eq!(gunzip(b"").unwrap(), b"");
        assert_eq!(gunzip(b"not gzip").unwrap_err().kind(), std::io::ErrorKind::InvalidInput);
        let corrupt = [&compressed[..12], &[0xff; 20]].concat();
        assert!(serde_json::from_slice::<Value>(&gunzip(&corrupt).unwrap()).is_err());
    }
}
