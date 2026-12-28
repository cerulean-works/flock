//! Decoding aws-chunked bodies with an unsigned trailer (`STREAMING-UNSIGNED-PAYLOAD-TRAILER`).
//!
//! Recent AWS SDKs and the aws CLI send uploads this way by default: the body is framed in chunks
//! (`<hex size>\r\n<data>\r\n`, ending with a zero-size chunk) and followed by trailing headers
//! that carry a checksum of the data, such as `x-amz-checksum-crc32`. The proxy unframes the body
//! and forwards plain bytes, so the upstream needn't support the encoding; it checks the trailing
//! checksum itself when it knows the algorithm.

use base64::Engine;
use bytes::{Buf, Bytes, BytesMut};
use futures_util::{Stream, StreamExt};
use sha1::Sha1;
use sha2::{Digest, Sha256};

/// Larger chunk-size lines or trailers than any SDK sends mean a malformed body.
const MAX_LINE: usize = 4096;

/// Why a body couldn't be decoded.
#[derive(Debug, Clone)]
pub enum DecodeError {
    /// Not valid aws-chunked framing, or the trailing checksum doesn't match.
    Chunked(String),
    /// Reading the client's body failed (it went away).
    Read(String),
}

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            DecodeError::Chunked(m) | DecodeError::Read(m) => f.write_str(m),
        }
    }
}

impl std::error::Error for DecodeError {}

fn chunked(message: impl Into<String>) -> DecodeError {
    DecodeError::Chunked(message.into())
}

enum Checksum {
    Crc32(crc32fast::Hasher),
    Sha1(Sha1),
    Sha256(Sha256),
}

impl Checksum {
    /// A running checksum for the trailer header `name`, or None if the proxy can't check it
    /// (CRC32C and CRC64NVME; TLS still protects the bytes).
    fn for_trailer(name: &str) -> Option<Self> {
        match name {
            "x-amz-checksum-crc32" => Some(Self::Crc32(crc32fast::Hasher::new())),
            "x-amz-checksum-sha1" => Some(Self::Sha1(Sha1::new())),
            "x-amz-checksum-sha256" => Some(Self::Sha256(Sha256::new())),
            _ => None,
        }
    }

    fn update(&mut self, data: &[u8]) {
        match self {
            Self::Crc32(h) => h.update(data),
            Self::Sha1(h) => h.update(data),
            Self::Sha256(h) => h.update(data),
        }
    }

    fn digest(self) -> Vec<u8> {
        match self {
            Self::Crc32(h) => h.finalize().to_be_bytes().to_vec(),
            Self::Sha1(h) => h.finalize().to_vec(),
            Self::Sha256(h) => h.finalize().to_vec(),
        }
    }
}

struct Input<S> {
    source: S,
    buffer: BytesMut,
    done: bool,
}

impl<S, E> Input<S>
where
    S: Stream<Item = Result<Bytes, E>> + Unpin,
    E: std::fmt::Display,
{
    async fn fill(&mut self) -> Result<bool, DecodeError> {
        if self.done {
            return Ok(false);
        }
        match self.source.next().await {
            Some(Ok(chunk)) => {
                self.buffer.extend_from_slice(&chunk);
                Ok(true)
            }
            Some(Err(e)) => Err(DecodeError::Read(e.to_string())),
            None => {
                self.done = true;
                Ok(false)
            }
        }
    }

    async fn line(&mut self) -> Result<Bytes, DecodeError> {
        let mut searched = 0;
        loop {
            if let Some(i) = self.buffer[searched..].windows(2).position(|w| w == b"\r\n") {
                let end = searched + i;
                let out = self.buffer.split_to(end).freeze();
                self.buffer.advance(2);
                return Ok(out);
            }
            searched = self.buffer.len().saturating_sub(1);
            if self.buffer.len() > MAX_LINE || !self.fill().await? {
                return Err(chunked("truncated or malformed chunk framing"));
            }
        }
    }
}

/// The data of an aws-chunked body, which must be exactly `decoded_length` bytes long; `trailer`
/// is the `x-amz-trailer` header (the trailing checksum's name), if any.
///
/// The last piece is held back until the trailer checks out: once the upstream has every byte of
/// the declared length, it stores the object whatever happens next.
pub fn decode<S, E>(
    source: S,
    decoded_length: u64,
    trailer: Option<String>,
) -> impl Stream<Item = Result<Bytes, DecodeError>> + Send + 'static
where
    S: Stream<Item = Result<Bytes, E>> + Unpin + Send + 'static,
    E: std::fmt::Display + Send + 'static,
{
    async_stream::try_stream! {
        let name = trailer.unwrap_or_default().trim().to_ascii_lowercase();
        let mut checksum = if name.is_empty() { None } else { Checksum::for_trailer(&name) };
        let mut input = Input { source, buffer: BytesMut::new(), done: false };
        let mut pending: Option<Bytes> = None;
        let mut total: u64 = 0;
        loop {
            let header = input.line().await?;
            let size_text = header.split(|&b| b == b';').next().unwrap_or_default();
            let size_text = std::str::from_utf8(size_text).map_err(|_| chunked("bad chunk size"))?.trim();
            let size = u64::from_str_radix(size_text, 16).map_err(|_| chunked("bad chunk size"))?;
            if size == 0 {
                break;
            }
            let mut remaining = size;
            while remaining > 0 {
                if input.buffer.is_empty() && !input.fill().await? {
                    Err(chunked("truncated chunk"))?;
                }
                let take = remaining.min(input.buffer.len() as u64) as usize;
                let piece = input.buffer.split_to(take).freeze();
                remaining -= take as u64;
                total += take as u64;
                if total > decoded_length {
                    Err(chunked("the body is longer than x-amz-decoded-content-length"))?;
                }
                if let Some(c) = checksum.as_mut() {
                    c.update(&piece);
                }
                if let Some(previous) = pending.replace(piece) {
                    yield previous;
                }
            }
            if !input.line().await?.is_empty() {
                Err(chunked("chunk data is not followed by CRLF"))?;
            }
        }
        if total != decoded_length {
            Err(chunked("the body is shorter than x-amz-decoded-content-length"))?;
        }
        let mut sent: Option<String> = None;
        loop {
            let line = input.line().await?;
            if line.is_empty() {
                break;
            }
            let text: String = line.iter().map(|&b| b as char).collect();
            let (key, value) = text.split_once(':').unwrap_or((&text, ""));
            if key.trim().to_ascii_lowercase() == name {
                sent = Some(value.trim().to_owned());
            }
        }
        if let Some(c) = checksum {
            let matches = sent
                .and_then(|s| base64::engine::general_purpose::STANDARD.decode(s).ok())
                .is_some_and(|s| s == c.digest());
            if !matches {
                Err(chunked(format!("the body does not match its {name} trailer")))?;
            }
        }
        if let Some(last) = pending {
            yield last;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use futures_util::stream;

    fn frame(data: &[u8], chunk: usize, trailer: Option<(&str, String)>) -> Vec<u8> {
        let mut out = Vec::new();
        for piece in data.chunks(chunk) {
            out.extend_from_slice(format!("{:x}\r\n", piece.len()).as_bytes());
            out.extend_from_slice(piece);
            out.extend_from_slice(b"\r\n");
        }
        out.extend_from_slice(b"0\r\n");
        if let Some((name, value)) = trailer {
            out.extend_from_slice(format!("{name}:{value}\r\n").as_bytes());
        }
        out.extend_from_slice(b"\r\n");
        out
    }

    fn crc(data: &[u8]) -> String {
        base64::engine::general_purpose::STANDARD.encode(crc32fast::hash(data).to_be_bytes())
    }

    async fn run(body: Vec<u8>, split: usize, length: u64, trailer: Option<&str>) -> Result<Vec<u8>, DecodeError> {
        let parts: Vec<Result<Bytes, std::io::Error>> =
            body.chunks(split).map(|c| Ok(Bytes::copy_from_slice(c))).collect();
        let decoded = decode(stream::iter(parts), length, trailer.map(str::to_owned));
        let mut decoded = std::pin::pin!(decoded);
        let mut out = Vec::new();
        while let Some(piece) = decoded.next().await {
            out.extend_from_slice(&piece?);
        }
        Ok(out)
    }

    #[tokio::test]
    async fn decodes_and_checks() {
        let data: Vec<u8> = (0..70_000u32).map(|i| (i % 251) as u8).collect();
        for split in [1, 7, 8192, 1 << 20] {
            let body = frame(&data, 8192, Some(("x-amz-checksum-crc32", crc(&data))));
            let out = run(body, split, data.len() as u64, Some("x-amz-checksum-crc32")).await.unwrap();
            assert_eq!(out, data);
        }
        let bad = frame(&data, 8192, Some(("x-amz-checksum-crc32", crc(b"x"))));
        assert!(matches!(
            run(bad, 4096, data.len() as u64, Some("x-amz-checksum-crc32")).await,
            Err(DecodeError::Chunked(_))
        ));
        let short = frame(&data, 8192, None);
        assert!(run(short.clone(), 4096, data.len() as u64 + 1, None).await.is_err());
        assert!(run(short[..short.len() - 5].to_vec(), 4096, data.len() as u64, None).await.is_err());
        let empty = frame(b"", 8192, Some(("x-amz-checksum-crc32", crc(b""))));
        assert_eq!(run(empty, 7, 0, Some("x-amz-checksum-crc32")).await.unwrap(), b"");
        // An unknown algorithm isn't checked.
        let other = frame(&data, 1000, Some(("x-amz-checksum-crc32c", "AAAA".into())));
        assert_eq!(run(other, 333, data.len() as u64, Some("x-amz-checksum-crc32c")).await.unwrap(), data);
    }

    #[tokio::test]
    async fn malformed_bodies_are_refused() {
        let data = b"hello, s3! ".repeat(1000);
        let length = data.len() as u64;
        let good = frame(&data, 4096, Some(("x-amz-checksum-crc32", crc(&data))));
        for (body, length) in [
            (frame(&data, 4096, None), length), // no checksum
            (good.clone(), length + 1),
            (good.clone(), length - 1),
            (good[..100].to_vec(), length),
            (b"zz\r\nhi\r\n0\r\n\r\n".to_vec(), 2), // no size
            (b"2\r\nhiX0\r\n\r\n".to_vec(), 2),     // no CRLF after the data
        ] {
            let refused = run(body, 7, length, Some("x-amz-checksum-crc32")).await;
            assert!(matches!(refused, Err(DecodeError::Chunked(_))));
        }
    }

    /// An upstream that got every declared byte would store the object, so a bad checksum must
    /// stop the body short.
    #[tokio::test]
    async fn the_last_piece_waits_for_the_checksum() {
        let data = b"hello, s3! ".repeat(1000);
        let body = frame(&data, data.len() / 2, Some(("x-amz-checksum-crc32", crc(b"other"))));
        let source = stream::iter([Ok::<_, std::io::Error>(Bytes::from(body))]);
        let decoded = decode(source, data.len() as u64, Some("x-amz-checksum-crc32".into()));
        let mut decoded = std::pin::pin!(decoded);
        let mut received = 0;
        let refused = loop {
            match decoded.next().await.expect("an error at the end") {
                Ok(piece) => received += piece.len(),
                Err(e) => break e,
            }
        };
        assert!(matches!(refused, DecodeError::Chunked(_)));
        assert!(received < data.len());
    }
}
