//! Log lines (052, D326): an object of JSON each, or text for a terminal.

use std::fmt::{self, Write as _};
use std::io::IsTerminal;

use anyhow::bail;
use opentelemetry::Context;
use opentelemetry::trace::TraceContextExt;
use serde_json::Value;
use tracing::field::{Field, Visit};
use tracing::{Event, Level, Subscriber};
use tracing_subscriber::EnvFilter;
use tracing_subscriber::field::RecordFields;
use tracing_subscriber::fmt::format::{FormatEvent, FormatFields, Writer};
use tracing_subscriber::fmt::{FmtContext, FormattedFields, MakeWriter};
use tracing_subscriber::registry::LookupSpan;

/// `FLOCK_LOG_FORMAT`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Format {
    /// Text on a terminal, JSON elsewhere.
    Auto,
    Json,
    Text,
}

impl Format {
    pub fn parse(value: &str) -> anyhow::Result<Self> {
        Ok(match value.to_ascii_lowercase().as_str() {
            "auto" => Self::Auto,
            "json" => Self::Json,
            "text" => Self::Text,
            _ => bail!("FLOCK_LOG_FORMAT must be auto, json or text, got {value:?}"),
        })
    }
}

/// Write every line of `level` and above, or what `RUST_LOG` asks for, to standard output.
pub fn init(level: &str, format: Format) {
    let filter = EnvFilter::try_from_env("RUST_LOG").unwrap_or_else(|_| {
        let level = match level {
            "warning" => "warn",
            "critical" => "error",
            other => other,
        };
        EnvFilter::new(format!("flock_s3_proxy={level},warn"))
    });
    let terminal = std::io::stdout().is_terminal();
    if format == Format::Json || (format == Format::Auto && !terminal) {
        tracing::subscriber::set_global_default(json(filter, std::io::stdout)).expect("no other subscriber");
    } else {
        // Colours only on a terminal: `docker logs` would show their escape codes.
        tracing_subscriber::fmt().with_env_filter(filter).with_target(false).with_ansi(terminal).init();
    }
    // The process aborts after a panic, so this is its last line.
    let print = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |panic| {
        tracing::error!(error = %panic, "panicked");
        print(panic);
    }));
}

/// Writes JSON lines to `out`.
pub fn json(filter: EnvFilter, out: impl for<'a> MakeWriter<'a> + Send + Sync + 'static) -> impl Subscriber {
    tracing_subscriber::fmt()
        .with_env_filter(filter)
        .with_ansi(false)
        .fmt_fields(Json)
        .event_format(Json)
        .with_writer(out)
        .finish()
}

struct Json;

/// Fields as the members of an object, each with a comma in front; an event's message apart.
#[derive(Default)]
struct Members {
    text: String,
    message: String,
}

impl Members {
    fn add(&mut self, field: &Field, value: Value) {
        match (field.name(), value) {
            ("message", Value::String(message)) => self.message = message,
            // The line's own keys, which no field may replace.
            ("time" | "level" | "logger" | "message" | "trace_id" | "span_id", _) => {}
            (name, value) => {
                let _ = write!(self.text, ",{}:{value}", Value::from(name));
            }
        }
    }
}

impl Visit for Members {
    fn record_debug(&mut self, field: &Field, value: &dyn fmt::Debug) {
        self.add(field, format!("{value:?}").into());
    }
    fn record_str(&mut self, field: &Field, value: &str) {
        self.add(field, value.into());
    }
    fn record_bool(&mut self, field: &Field, value: bool) {
        self.add(field, value.into());
    }
    fn record_i64(&mut self, field: &Field, value: i64) {
        self.add(field, value.into());
    }
    fn record_u64(&mut self, field: &Field, value: u64) {
        self.add(field, value.into());
    }
    fn record_f64(&mut self, field: &Field, value: f64) {
        self.add(field, value.into());
    }
}

impl<'w> FormatFields<'w> for Json {
    fn format_fields<R: RecordFields>(&self, mut writer: Writer<'w>, fields: R) -> fmt::Result {
        let mut members = Members::default();
        fields.record(&mut members);
        writer.write_str(&members.text)
    }
}

impl<S> FormatEvent<S, Json> for Json
where
    S: Subscriber + for<'a> LookupSpan<'a>,
{
    fn format_event(&self, ctx: &FmtContext<'_, S, Json>, mut out: Writer<'_>, event: &Event<'_>) -> fmt::Result {
        let mut members = Members::default();
        event.record(&mut members);
        let time = chrono::Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Millis, true);
        let level = match *event.metadata().level() {
            Level::ERROR => "error",
            Level::WARN => "warning",
            Level::INFO => "info",
            _ => "debug",
        };
        let (logger, message) = (Value::from(event.metadata().target()), Value::from(members.message));
        write!(out, r#"{{"time":"{time}","level":"{level}","logger":{logger},"message":{message}"#)?;
        Context::map_current(|context| {
            let span = context.span();
            let ids = span.span_context();
            if ids.is_valid() {
                write!(out, r#","trace_id":"{}""#, ids.trace_id())?;
                // A remote one is the caller's span.
                if !ids.is_remote() {
                    write!(out, r#","span_id":"{}""#, ids.span_id())?;
                }
            }
            Ok(())
        })?;
        for span in ctx.event_scope().into_iter().flatten() {
            if let Some(fields) = span.extensions().get::<FormattedFields<Json>>() {
                out.write_str(&fields.fields)?;
            }
        }
        writeln!(out, "{}}}", members.text)
    }
}

#[cfg(test)]
mod tests {
    use std::io::Write;
    use std::sync::Arc;

    use parking_lot::Mutex;

    use super::*;

    #[derive(Clone, Default)]
    struct Out(Arc<Mutex<Vec<u8>>>);

    impl Write for Out {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.0.lock().extend_from_slice(buf);
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn a_line_is_a_flat_object() {
        let out = Out::default();
        let to = out.clone();
        tracing::subscriber::with_default(json(EnvFilter::new("debug"), move || to.clone()), || {
            let _span = tracing::error_span!("request", request_id = "AB\"C").entered();
            let error = "line 1\nline \"2\" é";
            tracing::warn!(count = 3, duration_ms = 1.5, stale = true, error, path = %"/a", none = None::<&str>, "broke");
            tracing::info!(level = "mine", nan = f64::NAN, "other");
        });
        let text = String::from_utf8(out.0.lock().clone()).unwrap();
        let lines: Vec<Value> = text.lines().map(|line| serde_json::from_str(line).unwrap()).collect();
        let time = lines[0]["time"].as_str().unwrap();
        assert!(
            chrono::DateTime::parse_from_rfc3339(time).is_ok() && time.len() == 24 && time.ends_with('Z'),
            "{time}"
        );
        let expected = serde_json::json!({
            "time": time, "level": "warning", "logger": "flock_s3_proxy::logs::tests", "message": "broke",
            "request_id": "AB\"C", "count": 3, "duration_ms": 1.5, "stale": true,
            "error": "line 1\nline \"2\" é", "path": "/a",
        });
        assert_eq!(lines[0], expected);
        assert_eq!((&lines[1]["level"], &lines[1]["nan"]), (&"info".into(), &Value::Null));
    }

    #[test]
    fn formats() {
        assert_eq!(Format::parse("JSON").unwrap(), Format::Json);
        assert!(Format::parse("xml").is_err());
    }
}
