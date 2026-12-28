//! AWS Signature Version 4 for S3: checking clients' signatures and signing upstream requests.
//!
//! Only what S3 uses: `AWS4-HMAC-SHA256` in the `Authorization` header or in a presigned query
//! string, S3's URI encoding (paths are encoded once and never normalized), and the payload hash
//! taken from `x-amz-content-sha256` rather than computed. Of the streaming (aws-chunked)
//! payloads, only unsigned ones with a trailer are accepted (see `chunked`).
//!
//! Header values are kept with each byte as one character (latin-1), and hashed as UTF-8.

use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

use crate::error::S3Error;

pub const ALGORITHM: &str = "AWS4-HMAC-SHA256";
pub const UNSIGNED_PAYLOAD: &str = "UNSIGNED-PAYLOAD";
/// An aws-chunked body with trailing headers and no chunk signatures (see `chunked`).
pub const STREAMING_UNSIGNED_TRAILER: &str = "STREAMING-UNSIGNED-PAYLOAD-TRAILER";
pub const EMPTY_SHA256: &str = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
/// How far a request's own timestamp may be from ours, as S3 allows.
pub const MAX_SKEW: f64 = 15.0 * 60.0;
/// The longest a presigned URL may be valid for (seven days, as S3 allows).
pub const MAX_EXPIRES: i64 = 7 * 86400;

/// The query parameters a presigned URL carries for authentication; never forwarded upstream.
pub const AUTH_PARAMS: [&str; 7] = [
    "X-Amz-Algorithm",
    "X-Amz-Credential",
    "X-Amz-Date",
    "X-Amz-Expires",
    "X-Amz-SignedHeaders",
    "X-Amz-Signature",
    "X-Amz-Security-Token",
];

type HmacSha256 = Hmac<Sha256>;

fn hmac(key: &[u8], data: &[u8]) -> [u8; 32] {
    let mut mac = HmacSha256::new_from_slice(key).expect("HMAC takes any key length");
    mac.update(data);
    mac.finalize().into_bytes().into()
}

pub fn sha256_hex(data: &[u8]) -> String {
    hex::encode(Sha256::digest(data))
}

/// A request's SigV4 signature, parsed but not yet checked (that needs the secret).
#[derive(Debug, Clone)]
pub struct SignedRequest {
    pub access_key_id: String,
    /// As the client declared it: `UNSIGNED-PAYLOAD` or the hex SHA-256 of the body.
    pub payload_hash: String,
    pub signature: String,
    /// date/region/s3/aws4_request
    pub scope: String,
    pub amz_date: String,
    /// Canonical requests to try, in order: from the path as sent, and re-encoded with S3's
    /// rules (for clients that leave characters like "=" unescaped in the path).
    pub canonical_requests: Vec<String>,
}

impl SignedRequest {
    /// Whether the signature was made with `secret_access_key`.
    pub fn verify(&self, secret_access_key: &str) -> bool {
        let parts: Vec<&str> = self.scope.split('/').collect();
        let [date, region, service, _] = parts[..] else {
            return false;
        };
        let key = signing_key(secret_access_key, date, region, service);
        self.canonical_requests.iter().any(|c| {
            let sts = string_to_sign(&self.amz_date, &self.scope, c);
            let computed = hex::encode(hmac(&key, sts.as_bytes()));
            computed.as_bytes().ct_eq(self.signature.as_bytes()).into()
        })
    }
}

fn unreserved(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_' | b'~')
}

/// S3's encoding: every byte but `A-Za-z0-9-._~` (and `/` if `slash`) as %XX.
pub fn uri_encode(text: &str, slash: bool) -> String {
    const HEX: &[u8; 16] = b"0123456789ABCDEF";
    let mut out = String::with_capacity(text.len() + 8);
    for &b in text.as_bytes() {
        if unreserved(b) || (slash && b == b'/') {
            out.push(b as char);
        } else {
            out.push('%');
            out.push(HEX[(b >> 4) as usize] as char);
            out.push(HEX[(b & 15) as usize] as char);
        }
    }
    out
}

fn hex_value(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

/// Python's `urllib.parse.unquote`: %XX escapes decoded as UTF-8 (invalid sequences replaced),
/// malformed escapes left as they are, and characters beyond ASCII kept.
pub fn unquote(text: &str) -> String {
    if !text.contains('%') {
        return text.to_owned();
    }
    let mut out = String::with_capacity(text.len());
    let mut run: Vec<u8> = Vec::new();
    let flush = |run: &mut Vec<u8>, out: &mut String| {
        if !run.is_empty() {
            out.push_str(&String::from_utf8_lossy(run));
            run.clear();
        }
    };
    let mut chars = text.char_indices().peekable();
    let bytes = text.as_bytes();
    while let Some((i, c)) = chars.next() {
        if !c.is_ascii() {
            // Only ASCII runs are unquoted; other characters pass through.
            flush(&mut run, &mut out);
            out.push(c);
            continue;
        }
        if c == '%'
            && i + 2 < bytes.len()
            && let (Some(h), Some(l)) = (hex_value(bytes[i + 1]), hex_value(bytes[i + 2]))
        {
            run.push(h << 4 | l);
            chars.next();
            chars.next();
            continue;
        }
        run.push(c as u8);
    }
    flush(&mut run, &mut out);
    out
}

/// Decoded `(name, value)` pairs, in order; `+` stays a plus (S3 isn't form-encoded).
pub fn parse_query(raw_query: &str) -> Vec<(String, String)> {
    raw_query
        .split('&')
        .filter(|part| !part.is_empty())
        .map(|part| {
            let (name, value) = part.split_once('=').unwrap_or((part, ""));
            (unquote(name), unquote(value))
        })
        .collect()
}

pub fn canonical_query<'a>(params: impl IntoIterator<Item = (&'a str, &'a str)>) -> String {
    let mut encoded: Vec<(String, String)> =
        params.into_iter().map(|(k, v)| (uri_encode(k, false), uri_encode(v, false))).collect();
    encoded.sort();
    let mut out = String::new();
    for (i, (k, v)) in encoded.iter().enumerate() {
        if i > 0 {
            out.push('&');
        }
        out.push_str(k);
        out.push('=');
        out.push_str(v);
    }
    out
}

/// Python's `str.isspace` for the characters a latin-1 header value can hold.
fn py_space(c: char) -> bool {
    matches!(c, '\t' | '\n' | '\x0b' | '\x0c' | '\r' | '\x1c'..='\x1f' | ' ' | '\u{85}' | '\u{a0}')
}

/// `" ".join(value.split())`
fn collapse(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for word in value.split(py_space).filter(|w| !w.is_empty()) {
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    out
}

/// `name:value` lines for the `signed` header names (lowercase, sorted); `headers` have
/// lowercase names.
pub fn canonical_headers(headers: &[(String, String)], signed: &[String]) -> Result<String, S3Error> {
    let mut lines = String::new();
    for name in signed {
        let mut values = headers.iter().filter(|(n, _)| n == name).map(|(_, v)| collapse(v)).peekable();
        if values.peek().is_none() {
            return Err(S3Error::forbidden("AccessDenied", format!("signed header {name} is missing")));
        }
        lines.push_str(name);
        lines.push(':');
        lines.push_str(&values.collect::<Vec<_>>().join(","));
        lines.push('\n');
    }
    Ok(lines)
}

pub fn canonical_request<'a>(
    method: &str,
    canonical_uri: &str,
    params: impl IntoIterator<Item = (&'a str, &'a str)>,
    headers: &[(String, String)],
    signed: &[String],
    payload_hash: &str,
) -> Result<String, S3Error> {
    Ok([
        method.to_owned(),
        if canonical_uri.is_empty() { "/".to_owned() } else { canonical_uri.to_owned() },
        canonical_query(params),
        canonical_headers(headers, signed)?,
        signed.join(";"),
        payload_hash.to_owned(),
    ]
    .join("\n"))
}

pub fn string_to_sign(amz_date: &str, scope: &str, request: &str) -> String {
    format!("{ALGORITHM}\n{amz_date}\n{scope}\n{}", sha256_hex(request.as_bytes()))
}

pub fn signing_key(secret_access_key: &str, date: &str, region: &str, service: &str) -> [u8; 32] {
    let mut key = hmac(format!("AWS4{secret_access_key}").as_bytes(), date.as_bytes());
    for part in [region, service, "aws4_request"] {
        key = hmac(&key, part.as_bytes());
    }
    key
}

fn parse_time(amz_date: &str) -> Result<f64, S3Error> {
    chrono::NaiveDateTime::parse_from_str(amz_date, "%Y%m%dT%H%M%SZ")
        .map(|t| t.and_utc().timestamp() as f64)
        .map_err(|_| S3Error::forbidden("AccessDenied", "X-Amz-Date is not a valid timestamp"))
}

/// (access key id, scope) from `AKID/date/region/s3/aws4_request`.
fn parse_scope(credential: &str, amz_date: &str) -> Result<(String, String), S3Error> {
    let (access_key_id, scope) = credential.split_once('/').unwrap_or((credential, ""));
    let parts: Vec<&str> = scope.split('/').collect();
    if access_key_id.is_empty() || parts.len() != 4 || parts[3] != "aws4_request" {
        return Err(S3Error::new("AuthorizationQueryParametersError", "malformed credential scope", 400));
    }
    if parts[2] != "s3" {
        return Err(S3Error::forbidden("AccessDenied", "the credential scope is not for s3"));
    }
    if Some(parts[0]) != amz_date.get(..8).or(Some(amz_date)) {
        return Err(S3Error::forbidden("AccessDenied", "the credential date does not match X-Amz-Date"));
    }
    Ok((access_key_id.to_owned(), scope.to_owned()))
}

fn uris(raw_path: &str) -> Vec<String> {
    let normalized = uri_encode(&unquote(raw_path), true);
    if normalized == raw_path { vec![raw_path.to_owned()] } else { vec![raw_path.to_owned(), normalized] }
}

/// The signature on a request, from its `Authorization` header or presigned query.
///
/// `raw_path` is the path as sent (still percent-encoded) and `headers` every header as
/// received, with lowercase names. Fails for unsigned, malformed, stale or unsupported requests.
pub fn parse_request(
    method: &str,
    raw_path: &str,
    raw_query: &str,
    headers: &[(String, String)],
    now: f64,
) -> Result<SignedRequest, S3Error> {
    let first = |name: &str| headers.iter().find(|(n, _)| n == name).map(|(_, v)| v.as_str());
    let mut params = parse_query(raw_query);
    // dict(params): the last value of a name wins.
    let query = |name: &str| params.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v.clone());

    let (access_key_id, scope, signed, signature, payload_hash, amz_date);
    if let Some(authorization) = first("authorization") {
        let (algorithm, fields_text) = authorization.split_once(' ').unwrap_or((authorization, ""));
        if algorithm != ALGORITHM {
            return Err(S3Error::forbidden("AccessDenied", "only AWS4-HMAC-SHA256 signatures are supported"));
        }
        let mut fields: Vec<(&str, &str)> = Vec::new();
        for field in fields_text.split(',') {
            let field = field.trim_matches(py_space);
            fields.push(field.split_once('=').unwrap_or((field, "")));
        }
        let field = |name: &str| fields.iter().rev().find(|(n, _)| *n == name).map(|(_, v)| *v);
        let (Some(credential), Some(signed_headers), Some(sig)) =
            (field("Credential"), field("SignedHeaders"), field("Signature"))
        else {
            return Err(S3Error::new("AuthorizationHeaderMalformed", "malformed Authorization", 400));
        };
        let date = first("x-amz-date").ok_or_else(|| S3Error::forbidden("AccessDenied", "X-Amz-Date is required"))?;
        if (parse_time(date)? - now).abs() > MAX_SKEW {
            return Err(S3Error::forbidden(
                "RequestTimeTooSkewed",
                "the difference between the request time and the server's time is too large",
            ));
        }
        let hash = first("x-amz-content-sha256")
            .ok_or_else(|| S3Error::new("InvalidRequest", "x-amz-content-sha256 is required", 400))?;
        (access_key_id, scope) = parse_scope(credential, date)?;
        signed = signed_headers.split(';').map(str::to_owned).collect::<Vec<_>>();
        signature = sig.to_owned();
        payload_hash = hash.to_owned();
        amz_date = date.to_owned();
    } else if query("X-Amz-Signature").is_some() {
        if query("X-Amz-Algorithm").as_deref() != Some(ALGORITHM) {
            return Err(S3Error::forbidden("AccessDenied", "only AWS4-HMAC-SHA256 signatures are supported"));
        }
        let malformed = || S3Error::new("AuthorizationQueryParametersError", "malformed presigned query", 400);
        let date = query("X-Amz-Date").ok_or_else(malformed)?;
        let credential = query("X-Amz-Credential").ok_or_else(malformed)?;
        let signed_headers = query("X-Amz-SignedHeaders").ok_or_else(malformed)?;
        let expires: i64 =
            query("X-Amz-Expires").and_then(|e| e.trim_matches(py_space).parse().ok()).ok_or_else(malformed)?;
        if !(0 < expires && expires <= MAX_EXPIRES) {
            return Err(S3Error::new("AuthorizationQueryParametersError", "X-Amz-Expires is out of range", 400));
        }
        let issued = parse_time(&date)?;
        if issued - now > MAX_SKEW {
            return Err(S3Error::forbidden("AccessDenied", "the request is not valid yet"));
        }
        if issued + (expires as f64) < now {
            return Err(S3Error::forbidden("AccessDenied", "Request has expired"));
        }
        (access_key_id, scope) = parse_scope(&credential, &date)?;
        signature = query("X-Amz-Signature").unwrap_or_default();
        signed = signed_headers.split(';').map(str::to_owned).collect();
        // Presigned URLs never sign the body.
        payload_hash = UNSIGNED_PAYLOAD.to_owned();
        amz_date = date;
        params.retain(|(k, _)| k != "X-Amz-Signature");
    } else {
        return Err(S3Error::forbidden("AccessDenied", "the request is not signed"));
    }

    // Unsigned aws-chunked bodies (recent SDKs' default) are decoded by the proxy; signed chunks
    // would need every chunk's signature checked.
    if payload_hash.starts_with("STREAMING-") && payload_hash != STREAMING_UNSIGNED_TRAILER {
        return Err(S3Error::new("NotImplemented", "signed aws-chunked uploads are not supported", 501));
    }
    if payload_hash != UNSIGNED_PAYLOAD
        && payload_hash != STREAMING_UNSIGNED_TRAILER
        && (payload_hash.len() != 64 || !payload_hash.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f')))
    {
        return Err(S3Error::new("InvalidArgument", "x-amz-content-sha256 is not valid", 400));
    }
    if !signed.iter().any(|s| s == "host") {
        return Err(S3Error::forbidden("AccessDenied", "the host header must be signed"));
    }
    let path = if raw_path.is_empty() { "/" } else { raw_path };
    let canonical_requests = uris(path)
        .iter()
        .map(|uri| {
            canonical_request(
                method,
                uri,
                params.iter().map(|(k, v)| (k.as_str(), v.as_str())),
                headers,
                &signed,
                &payload_hash,
            )
        })
        .collect::<Result<Vec<_>, _>>()?;
    Ok(SignedRequest { access_key_id, payload_hash, signature, scope, amz_date, canonical_requests })
}

pub fn amz_date(now: f64) -> String {
    let t = chrono::DateTime::from_timestamp(now as i64, 0).expect("a valid time");
    t.format("%Y%m%dT%H%M%SZ").to_string()
}

/// Signs requests with one key, caching the day's signing key.
pub struct Signer {
    pub access_key_id: String,
    secret_access_key: String,
    pub region: String,
    cached: parking_lot::Mutex<Option<(String, [u8; 32])>>,
}

impl Signer {
    pub fn new(access_key_id: String, secret_access_key: String, region: String) -> Self {
        Self { access_key_id, secret_access_key, region, cached: parking_lot::Mutex::new(None) }
    }

    fn key(&self, date: &str) -> [u8; 32] {
        let mut cached = self.cached.lock();
        if let Some((d, key)) = cached.as_ref()
            && d == date
        {
            return *key;
        }
        let key = signing_key(&self.secret_access_key, date, &self.region, "s3");
        *cached = Some((date.to_owned(), key));
        key
    }

    /// `headers` plus `host`, `x-amz-date`, `x-amz-content-sha256` and `authorization`,
    /// signing every header; `path` must already be URI-encoded.
    #[allow(clippy::too_many_arguments)]
    pub fn sign(
        &self,
        method: &str,
        host: &str,
        path: &str,
        params: &[(String, String)],
        headers: Vec<(String, String)>,
        payload_hash: &str,
        now: f64,
    ) -> Vec<(String, String)> {
        let date = amz_date(now);
        // A dict: lowercase names, the last value of a name wins.
        let mut out: indexmap::IndexMap<String, String> = indexmap::IndexMap::new();
        for (name, value) in headers {
            out.insert(name.to_ascii_lowercase(), value);
        }
        out.insert("host".into(), host.into());
        out.insert("x-amz-date".into(), date.clone());
        out.insert("x-amz-content-sha256".into(), payload_hash.into());
        let mut signed: Vec<String> = out.keys().cloned().collect();
        signed.sort();
        let scope = format!("{}/{}/s3/aws4_request", &date[..8], self.region);
        let items: Vec<(String, String)> = out.iter().map(|(k, v)| (k.clone(), v.clone())).collect();
        let request = canonical_request(
            method,
            path,
            params.iter().map(|(k, v)| (k.as_str(), v.as_str())),
            &items,
            &signed,
            payload_hash,
        )
        .expect("every signed header is present");
        let signature = hex::encode(hmac(&self.key(&date[..8]), string_to_sign(&date, &scope, &request).as_bytes()));
        let mut items = items;
        items.push((
            "authorization".into(),
            format!(
                "{ALGORITHM} Credential={}/{scope}, SignedHeaders={}, Signature={signature}",
                self.access_key_id,
                signed.join(";")
            ),
        ));
        items
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encoding() {
        assert_eq!(uri_encode("a b+c=d/ü~", true), "a%20b%2Bc%3Dd/%C3%BC~");
        assert_eq!(uri_encode("a/b", false), "a%2Fb");
        assert_eq!(unquote("a%20b%2Bc%3dd%zz%"), "a b+c=d%zz%");
        assert_eq!(unquote("%C3%BC%FF"), "ü\u{fffd}");
        assert_eq!(
            parse_query("a=1&&b&c=x+y%2F"),
            vec![("a".into(), "1".into()), ("b".into(), "".into()), ("c".into(), "x+y/".into())]
        );
    }

    const HOST: &str = "examplebucket.s3.amazonaws.com";
    const SECRET: &str = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY";
    const DATE: &str = "20130524T000000Z";

    /// The headers of AWS's documented examples, with their `Authorization`.
    fn example(more: &[(&str, &str)], payload: &str, signed: &str, signature: &str) -> Vec<(String, String)> {
        let authorization = format!(
            "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,\
             SignedHeaders={signed},Signature={signature}"
        );
        let headers = [("host", HOST), ("x-amz-date", DATE), ("x-amz-content-sha256", payload)];
        let headers = headers.iter().chain(more).copied().chain([("authorization", authorization.as_str())]);
        headers.map(|(k, v)| (k.to_owned(), v.to_owned())).collect()
    }

    fn get_object() -> Vec<(String, String)> {
        example(
            &[("range", "bytes=0-9")],
            EMPTY_SHA256,
            "host;range;x-amz-content-sha256;x-amz-date",
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        )
    }

    fn code(refused: Result<SignedRequest, S3Error>) -> (String, u16) {
        refused.map(|_| ()).map_err(|e| (e.code.into_owned(), e.status)).unwrap_err()
    }

    /// "Signature Calculations for the Authorization Header" in S3's documentation.
    #[test]
    fn aws_header_examples() {
        let now = parse_time(DATE).unwrap();
        let hash = sha256_hex(b"Welcome to Amazon S3.");
        let put = [("date", "Fri, 24 May 2013 00:00:00 GMT"), ("x-amz-storage-class", "REDUCED_REDUNDANCY")];
        let plain = "host;x-amz-content-sha256;x-amz-date";
        for (method, path, query, headers) in [
            ("GET", "/test.txt", "", get_object()),
            (
                "PUT",
                "/test%24file.text",
                "",
                example(
                    &put,
                    &hash,
                    "date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class",
                    "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd",
                ),
            ),
            (
                "GET",
                "/",
                "lifecycle",
                example(&[], EMPTY_SHA256, plain, "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
            ),
            (
                "GET",
                "/",
                "max-keys=2&prefix=J",
                example(&[], EMPTY_SHA256, plain, "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"),
            ),
        ] {
            let signed = parse_request(method, path, query, &headers, now).unwrap();
            assert_eq!(signed.access_key_id, "AKIAIOSFODNN7EXAMPLE");
            assert!(signed.verify(SECRET), "{method} {path}?{query}");
            assert!(!signed.verify("wrong"));
            let elsewhere = parse_request(method, &format!("{path}x"), query, &headers, now).unwrap();
            assert!(!elsewhere.verify(SECRET));
        }
        // Any change to what was signed breaks it.
        for (name, value) in [("range", "bytes=0-10"), ("x-amz-content-sha256", UNSIGNED_PAYLOAD)] {
            let mut headers = get_object();
            headers.iter_mut().find(|(n, _)| n == name).unwrap().1 = value.into();
            assert!(!parse_request("GET", "/test.txt", "", &headers, now).unwrap().verify(SECRET), "{name}");
        }
    }

    /// "Authenticating Requests: Using Query Parameters" in S3's documentation.
    #[test]
    fn aws_presigned_example() {
        let query = format!(
            "X-Amz-Algorithm=AWS4-HMAC-SHA256\
             &X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request\
             &X-Amz-Date={DATE}&X-Amz-Expires=86400&X-Amz-SignedHeaders=host\
             &X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
        );
        let host = [("host".to_owned(), HOST.to_owned())];
        let at = |seconds: f64| parse_request("GET", "/test.txt", &query, &host, parse_time(DATE).unwrap() + seconds);
        let signed = at(3600.0).unwrap();
        assert!(signed.verify(SECRET));
        assert_eq!(signed.payload_hash, UNSIGNED_PAYLOAD);
        assert_eq!(code(at(86401.0)), ("AccessDenied".into(), 403));
        assert_eq!(code(at(-16.0 * 60.0)), ("AccessDenied".into(), 403));
    }

    #[test]
    fn requests_refused_before_their_key_is_looked_up() {
        let now = parse_time(DATE).unwrap();
        let parse = |headers: &[(String, String)], now: f64| parse_request("GET", "/test.txt", "", headers, now);
        assert!(parse(&get_object(), now + 14.0 * 60.0).unwrap().verify(SECRET));
        assert_eq!(code(parse(&get_object(), now + 16.0 * 60.0)), ("RequestTimeTooSkewed".into(), 403));
        let with = |name: &str, change: fn(&str) -> String| {
            let mut headers = get_object();
            let value = &mut headers.iter_mut().find(|(n, _)| n == name).unwrap().1;
            *value = change(value);
            code(parse(&headers, now))
        };
        let streaming = with("x-amz-content-sha256", |_| "STREAMING-AWS4-HMAC-SHA256-PAYLOAD".into());
        assert_eq!(streaming, ("NotImplemented".into(), 501));
        assert_eq!(with("x-amz-content-sha256", |_| "abc".into()), ("InvalidArgument".into(), 400));
        assert_eq!(with("authorization", |_| "AWS AKID:sig".into()).0, "AccessDenied");
        assert_eq!(with("authorization", |v| v.replace("host;", "")).0, "AccessDenied"); // host not signed
        assert_eq!(with("authorization", |v| v.replace("/s3/", "/ec2/")).0, "AccessDenied");
        assert_eq!(code(parse(&[("host".into(), HOST.into())], now)).0, "AccessDenied"); // not signed
    }

    #[test]
    fn sign_then_verify() {
        let signer = Signer::new("AKID".into(), "secret".into(), "us-east-1".into());
        let now = 1_700_000_000.0;
        let params = vec![("list-type".to_owned(), "2".to_owned()), ("prefix".into(), "a b/".into())];
        let out = signer.sign(
            "GET",
            "h:9000",
            "/b%20c/k",
            &params,
            vec![("Range".into(), "bytes=0-1".into())],
            EMPTY_SHA256,
            now,
        );
        let query = "list-type=2&prefix=a%20b%2F";
        let signed = parse_request("GET", "/b%20c/k", query, &out, now).unwrap();
        assert_eq!(signed.access_key_id, "AKID");
        assert!(signed.verify("secret"));
    }
}
