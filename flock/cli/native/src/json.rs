//! JSON as Python prints it, so an answer passed on is the same text from either command.

use serde_json::Value;

/// Whether Python takes a JSON value as true.
pub fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(value) => *value,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(items) => !items.is_empty(),
    }
}

/// `json.dumps(value, indent=2)`, or `json.dumps(value)` without `indent`.
pub fn dumps(value: &Value, indent: bool) -> String {
    let mut out = String::new();
    write(&mut out, value, indent.then_some(1));
    out
}

fn write(out: &mut String, value: &Value, depth: Option<usize>) {
    let (open, close, items): (char, char, Vec<(Option<&String>, &Value)>) = match value {
        Value::Array(items) => ('[', ']', items.iter().map(|item| (None, item)).collect()),
        Value::Object(items) => ('{', '}', items.iter().map(|(key, item)| (Some(key), item)).collect()),
        Value::String(text) => return quote(out, text),
        Value::Number(number) => return out.push_str(&number_text(number.as_str())),
        other => return out.push_str(&other.to_string()),
    };
    out.push(open);
    for (index, (key, item)) in items.iter().enumerate() {
        match depth {
            Some(depth) => {
                out.push_str(if index > 0 { ",\n" } else { "\n" });
                out.push_str(&"  ".repeat(depth));
            }
            None if index > 0 => out.push_str(", "),
            None => {}
        }
        if let Some(key) = key {
            quote(out, key);
            out.push_str(": ");
        }
        write(out, item, depth.map(|depth| depth + 1));
    }
    if let (Some(depth), false) = (depth, items.is_empty()) {
        out.push('\n');
        out.push_str(&"  ".repeat(depth - 1));
    }
    out.push(close);
}

/// A string with everything past ASCII escaped, as Python does unless told otherwise.
fn quote(out: &mut String, text: &str) {
    out.push('"');
    for unit in text.encode_utf16() {
        match unit {
            0x22 => out.push_str("\\\""),
            0x5C => out.push_str("\\\\"),
            0x0A => out.push_str("\\n"),
            0x0D => out.push_str("\\r"),
            0x09 => out.push_str("\\t"),
            0x0C => out.push_str("\\f"),
            0x08 => out.push_str("\\b"),
            0x20..=0x7E => out.push(unit as u8 as char),
            _ => out.push_str(&format!("\\u{unit:04x}")),
        }
    }
    out.push('"');
}

/// A JSON number as Python prints it once read: whole numbers as they are, others by `repr(float)`.
fn number_text(text: &str) -> String {
    match text.parse::<f64>() {
        Ok(number) if text.contains(['.', 'e', 'E']) => float(number),
        _ if text == "-0" => "0".to_string(),
        _ => text.to_string(),
    }
}

/// `repr(number)`: the fewest digits that read back the same, with an exponent below 1e-4 and from 1e16.
fn float(number: f64) -> String {
    if number.is_infinite() {
        return if number > 0.0 { "Infinity" } else { "-Infinity" }.to_string();
    }
    let scientific = format!("{number:e}");
    let (digits, exponent) = scientific.split_once('e').expect("Rust writes an exponent");
    let exponent: i32 = exponent.parse().expect("a whole exponent");
    if number != 0.0 && !(-4..16).contains(&exponent) {
        let sign = if exponent < 0 { '-' } else { '+' };
        return format!("{digits}e{sign}{:02}", exponent.abs());
    }
    let plain = number.to_string();
    if plain.contains('.') { plain } else { format!("{plain}.0") }
}

/// A value in a sentence, as Python's `str` gives it. `None` for a list or an object.
pub fn text(value: &Value) -> Option<String> {
    match value {
        Value::Null => Some("None".to_string()),
        Value::Bool(true) => Some("True".to_string()),
        Value::Bool(false) => Some("False".to_string()),
        Value::Number(number) => Some(number_text(number.as_str())),
        Value::String(text) => Some(text.clone()),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_print_as_python_prints_them() {
        for (given, printed) in [
            ("1", "1"),
            ("1.0", "1.0"),
            ("-0.0", "-0.0"),
            ("1e3", "1000.0"),
            ("1e16", "1e+16"),
            ("9999999999999998.0", "9999999999999998.0"),
            ("0.0001", "0.0001"),
            ("0.00001", "1e-05"),
            ("1.5e300", "1.5e+300"),
            ("123456789012345678901234567890", "123456789012345678901234567890"),
        ] {
            assert_eq!(number_text(given), printed, "{given}");
        }
    }
}
