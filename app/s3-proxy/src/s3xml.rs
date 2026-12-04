//! S3's XML bodies: errors, bucket listings, and mapping upstream bucket names back.

use quick_xml::events::{BytesEnd, BytesStart, BytesText, Event};
use quick_xml::{Reader, Writer};

pub const NS: &str = "http://s3.amazonaws.com/doc/2006-03-01/";
const DECLARATION: &[u8] = b"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n";

pub fn escape(text: &str) -> String {
    quick_xml::escape::escape(text).into_owned()
}

fn local(name: &[u8]) -> &[u8] {
    match name.iter().rposition(|&b| b == b':') {
        Some(i) => &name[i + 1..],
        None => name,
    }
}

/// An S3 error's body.
pub fn error_body(code: &str, message: &str, resource: &str, bucket: Option<&str>, request_id: &str) -> Vec<u8> {
    let mut out = DECLARATION.to_vec();
    out.extend_from_slice(b"<Error>");
    let mut field = |name: &str, text: &str| {
        out.extend_from_slice(format!("<{name}>{}</{name}>", escape(text)).as_bytes());
    };
    field("Code", code);
    field("Message", message);
    if let Some(bucket) = bucket {
        field("BucketName", bucket);
    }
    field("Resource", resource);
    field("RequestId", request_id);
    out.extend_from_slice(b"</Error>");
    out
}

/// (code, message) of an upstream error body, if it is one: a well-formed document whose root
/// is `Error`.
pub fn parse_error(body: &[u8]) -> Option<(String, String)> {
    let mut reader = Reader::from_reader(body);
    let mut depth = 0usize;
    let mut root_is_error = false;
    let (mut code, mut message): (Option<String>, Option<String>) = (None, None);
    let mut field: Option<&'static str> = None;
    let mut text = String::new();
    let mut seen_root = false;
    loop {
        match reader.read_event() {
            Err(_) => return None,
            Ok(Event::Eof) => break,
            Ok(Event::Start(e)) => {
                depth += 1;
                if depth == 1 {
                    if seen_root {
                        return None; // a second root: not well-formed
                    }
                    seen_root = true;
                    root_is_error = local(e.name().as_ref()) == b"Error";
                } else if depth == 2 && root_is_error {
                    field = match local(e.name().as_ref()) {
                        b"Code" if code.is_none() => Some("Code"),
                        b"Message" if message.is_none() => Some("Message"),
                        _ => None,
                    };
                    text.clear();
                }
            }
            Ok(Event::Empty(e)) => {
                if depth == 0 {
                    if seen_root {
                        return None;
                    }
                    seen_root = true;
                    root_is_error = local(e.name().as_ref()) == b"Error";
                } else if depth == 1 && root_is_error {
                    match local(e.name().as_ref()) {
                        b"Code" if code.is_none() => code = Some(String::new()),
                        b"Message" if message.is_none() => message = Some(String::new()),
                        _ => {}
                    }
                }
            }
            Ok(Event::End(_)) => {
                if depth == 2 {
                    match field.take() {
                        Some("Code") => code = Some(std::mem::take(&mut text)),
                        Some("Message") => message = Some(std::mem::take(&mut text)),
                        _ => {}
                    }
                }
                depth = depth.checked_sub(1)?;
            }
            Ok(Event::Text(t)) => {
                if depth == 0 && !t.iter().all(u8::is_ascii_whitespace) {
                    return None;
                }
                if field.is_some() && depth == 2 {
                    text.push_str(&t.unescape().ok()?);
                }
            }
            Ok(Event::CData(t)) => {
                if field.is_some() && depth == 2 {
                    text.push_str(&String::from_utf8_lossy(&t));
                }
            }
            Ok(_) => {}
        }
    }
    if !seen_root || depth != 0 || !root_is_error {
        return None;
    }
    let code = code.filter(|c| !c.is_empty()).unwrap_or_else(|| "InternalError".into());
    Some((code, message.unwrap_or_default()))
}

/// ListBuckets' answer for `(name, creation date)` pairs.
pub fn list_buckets<'a>(buckets: impl IntoIterator<Item = (&'a str, String)>) -> Vec<u8> {
    let mut out = DECLARATION.to_vec();
    out.extend_from_slice(
        format!(
            "<ListAllMyBucketsResult xmlns=\"{NS}\"><Owner><ID>flock</ID><DisplayName>flock</DisplayName></Owner><Buckets>"
        )
        .as_bytes(),
    );
    for (name, created) in buckets {
        out.extend_from_slice(
            format!("<Bucket><Name>{}</Name><CreationDate>{}</CreationDate></Bucket>", escape(name), escape(&created))
                .as_bytes(),
        );
    }
    out.extend_from_slice(b"</Buckets></ListAllMyBucketsResult>");
    out
}

/// GetBucketLocation's answer: empty for us-east-1, as S3 has it.
pub fn location(region: &str) -> Vec<u8> {
    let mut out = DECLARATION.to_vec();
    if region == "us-east-1" {
        out.extend_from_slice(format!("<LocationConstraint xmlns=\"{NS}\" />").as_bytes());
    } else {
        out.extend_from_slice(
            format!("<LocationConstraint xmlns=\"{NS}\">{}</LocationConstraint>", escape(region)).as_bytes(),
        );
    }
    out
}

#[derive(Clone, Copy, PartialEq)]
enum Capture {
    Name,
    Location,
}

/// An upstream answer with the bucket `upstream` called `bucket` again, where S3 names it: a
/// listing's `Name`, a multipart result's `Bucket`, and `Location` (replaced by `location` when
/// given). Owners and initiators (the global user) are dropped. `None` if it isn't XML.
pub fn rename(body: &[u8], upstream: &str, bucket: &str, location: Option<&str>) -> Option<Vec<u8>> {
    let mut reader = Reader::from_reader(body);
    let mut writer = Writer::new(Vec::with_capacity(body.len() + 64));
    writer.get_mut().extend_from_slice(DECLARATION);
    let mut depth = 0usize;
    let mut skip_from: Option<usize> = None;
    let mut capture: Option<(Capture, BytesStart<'static>, String)> = None;
    let mut roots = 0;
    loop {
        let event = reader.read_event().ok()?;
        match event {
            Event::Eof => break,
            Event::Start(e) => {
                depth += 1;
                if depth == 1 {
                    roots += 1;
                }
                if skip_from.is_some() {
                    continue;
                }
                let name = local(e.name().as_ref()).to_vec();
                if depth >= 2 && (name == b"Owner" || name == b"Initiator") {
                    skip_from = Some(depth);
                    continue;
                }
                if depth == 2 {
                    let kind = match &name[..] {
                        b"Name" | b"Bucket" => Some(Capture::Name),
                        b"Location" if location.is_some() => Some(Capture::Location),
                        _ => None,
                    };
                    if let Some(kind) = kind {
                        capture = Some((kind, e.into_owned(), String::new()));
                        continue;
                    }
                }
                if let Some((_, start, text)) = capture.take() {
                    // A child element inside Name/Bucket: not a plain text field, keep it as is.
                    writer.write_event(Event::Start(start)).ok()?;
                    writer.write_event(Event::Text(BytesText::new(&text))).ok()?;
                }
                writer.write_event(Event::Start(e)).ok()?;
            }
            Event::Empty(e) => {
                if depth == 0 {
                    roots += 1;
                }
                if skip_from.is_some() {
                    continue;
                }
                let name = local(e.name().as_ref()).to_vec();
                if depth >= 1 && (name == b"Owner" || name == b"Initiator") {
                    continue;
                }
                if depth == 1
                    && name == b"Location"
                    && let Some(url) = location
                {
                    let end = e.to_end().into_owned();
                    writer.write_event(Event::Start(e)).ok()?;
                    writer.write_event(Event::Text(BytesText::new(url))).ok()?;
                    writer.write_event(Event::End(end)).ok()?;
                    continue;
                }
                writer.write_event(Event::Empty(e)).ok()?;
            }
            Event::End(e) => {
                if let Some(from) = skip_from {
                    if depth == from {
                        skip_from = None;
                    }
                    depth = depth.checked_sub(1)?;
                    continue;
                }
                depth = depth.checked_sub(1)?;
                if let Some((kind, start, text)) = capture.take() {
                    let replaced = match kind {
                        Capture::Name if text == upstream => bucket,
                        Capture::Location => location.unwrap_or(&text),
                        Capture::Name => &text,
                    };
                    writer.write_event(Event::Start(start)).ok()?;
                    writer.write_event(Event::Text(BytesText::new(replaced))).ok()?;
                    writer.write_event(Event::End(BytesEnd::new(String::from_utf8_lossy(e.name().as_ref())))).ok()?;
                    continue;
                }
                writer.write_event(Event::End(e)).ok()?;
            }
            Event::Text(t) => {
                if depth == 0 {
                    if !t.iter().all(u8::is_ascii_whitespace) {
                        return None;
                    }
                    continue;
                }
                if skip_from.is_some() {
                    continue;
                }
                if let Some((_, _, text)) = capture.as_mut() {
                    text.push_str(&t.unescape().ok()?);
                    continue;
                }
                writer.write_event(Event::Text(t)).ok()?;
            }
            Event::CData(t) => {
                if skip_from.is_some() || depth == 0 {
                    continue;
                }
                if let Some((_, _, text)) = capture.as_mut() {
                    text.push_str(&String::from_utf8_lossy(&t));
                    continue;
                }
                writer.write_event(Event::CData(t)).ok()?;
            }
            // Declarations, comments, processing instructions and doctypes go, as ElementTree
            // drops them.
            _ => {}
        }
    }
    if roots != 1 || depth != 0 {
        return None;
    }
    Some(writer.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn errors() {
        let body = br#"<?xml version="1.0" encoding="UTF-8"?><Error><Code>NoSuchKey</Code><Message>a &amp; b</Message></Error>"#;
        assert_eq!(parse_error(body), Some(("NoSuchKey".into(), "a & b".into())));
        let ns = format!(r#"<Error xmlns="{NS}"><Code/><Message>m</Message></Error>"#);
        assert_eq!(parse_error(ns.as_bytes()), Some(("InternalError".into(), "m".into())));
        assert_eq!(parse_error(b"<ListBucketResult/>"), None);
        assert_eq!(parse_error(b""), None);
        assert_eq!(parse_error(b"<Error><Code>x</Code>"), None);
        let made = error_body("NoSuchBucket", "<x>", "/b", Some("b"), "id");
        assert_eq!(parse_error(&made), Some(("NoSuchBucket".into(), "<x>".into())));
    }

    #[test]
    fn renames() {
        let body = format!(
            r#"<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="{NS}"><Name>up-1</Name><Prefix></Prefix><Contents><Key>Name</Key><Owner><ID>g</ID></Owner></Contents></ListBucketResult>"#
        );
        let out = String::from_utf8(rename(body.as_bytes(), "up-1", "mine", None).unwrap()).unwrap();
        assert!(out.contains("<Name>mine</Name>"), "{out}");
        assert!(out.contains("<Key>Name</Key>"));
        assert!(!out.contains("Owner"));
        let done = r#"<CompleteMultipartUploadResult><Location>http://up/up-1/k</Location><Bucket>up-1</Bucket><Key>k</Key><ETag>"e"</ETag></CompleteMultipartUploadResult>"#;
        let out = String::from_utf8(rename(done.as_bytes(), "up-1", "mine", Some("http://p/mine/k")).unwrap()).unwrap();
        assert!(out.contains("<Location>http://p/mine/k</Location><Bucket>mine</Bucket>"), "{out}");
        assert!(out.contains("<ETag>&quot;e&quot;</ETag>") || out.contains("<ETag>\"e\"</ETag>"), "{out}");
        assert!(rename(b"not xml", "a", "b", None).is_none());
    }
}
