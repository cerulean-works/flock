//! Why a request fails, and the S3 error it's answered with.

use std::borrow::Cow;

/// A request refused with an S3 error (`SigV4Error` and `S3Error` in the Python proxy).
#[derive(Debug, Clone)]
pub struct S3Error {
    pub code: Cow<'static, str>,
    pub message: Cow<'static, str>,
    pub status: u16,
}

impl S3Error {
    pub fn new(code: impl Into<Cow<'static, str>>, message: impl Into<Cow<'static, str>>, status: u16) -> Self {
        Self { code: code.into(), message: message.into(), status }
    }

    /// A 403, SigV4Error's default status.
    pub fn forbidden(code: impl Into<Cow<'static, str>>, message: impl Into<Cow<'static, str>>) -> Self {
        Self::new(code, message, 403)
    }

    pub fn not_implemented(message: impl Into<Cow<'static, str>>) -> Self {
        Self::new("NotImplemented", message, 501)
    }
}

/// Everything a request can fail with.
#[derive(Debug)]
pub enum Failure {
    /// Refused, with this S3 error.
    S3(S3Error),
    /// The client's aws-chunked body is malformed or fails its checksum.
    Chunked(String),
    /// The upstream server couldn't be reached, or failed mid-request.
    Upstream(reqwest::Error),
    /// The database (or something else of ours) failed.
    Internal(String),
}

impl From<S3Error> for Failure {
    fn from(e: S3Error) -> Self {
        Failure::S3(e)
    }
}

impl From<tokio_postgres::Error> for Failure {
    fn from(e: tokio_postgres::Error) -> Self {
        Failure::Internal(format!("database: {e}"))
    }
}

impl From<deadpool_postgres::PoolError> for Failure {
    fn from(e: deadpool_postgres::PoolError) -> Self {
        Failure::Internal(format!("database pool: {e}"))
    }
}
