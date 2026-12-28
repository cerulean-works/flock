//! Flock's S3 proxy (D61, 047): keys of its own in front of one upstream S3 server.

/// The crate's version and, in images CI builds, the commit (`FLOCK_COMMIT` at build time).
pub const VERSION: &str = match option_env!("FLOCK_COMMIT") {
    Some(commit) => commit,
    None => env!("CARGO_PKG_VERSION"),
};

pub mod admin;
pub mod bus;
pub mod chunked;
pub mod config;
pub mod db;
pub mod directory;
pub mod error;
pub mod logs;
pub mod metrics;
pub mod policy;
pub mod proxy;
pub mod s3xml;
pub mod server;
pub mod sigv4;
pub mod telemetry;
pub mod traces;
pub mod upstream;
