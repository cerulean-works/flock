//! How datasets and models are named, as `flock.hub._scope` and `Ref` in `flock.hub.models._common`
//! read them. `None` is a name they refuse, which Python then explains.

/// `project=` as its org and name: `org/project`, or a name in `org`.
pub fn split_project(project: &str, org: Option<&str>) -> Option<(Option<String>, String)> {
    let (owner, name) = match project.split_once('/') {
        Some((owner, name)) => (Some(owner), name),
        None => (org, project),
    };
    if name.is_empty() || owner == Some("") || (org.is_some() && owner != org) {
        return None;
    }
    Some((owner.map(String::from), name.to_string()))
}

/// One segment of a route, escaped so that it can't change which route is called.
pub fn segment(name: &str) -> Option<String> {
    (!matches!(name, "" | "." | "..")).then(|| escape(name))
}

/// Percent-encodes all but the characters that never need it.
pub fn escape(text: &str) -> String {
    let mut out = String::new();
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || b"-._~".contains(&byte) {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// A model reference: a model's path in its org's global scope or in a project, and maybe a version.
/// `org` is `None` when it's the default org's.
#[derive(Debug, PartialEq)]
pub struct Ref {
    pub org: Option<String>,
    pub project: Option<String>,
    pub name: String,
    pub version: Option<String>,
}

#[derive(Clone, Copy, PartialEq)]
pub enum Kind {
    Version,
    Model,
    /// A folder of models, whose path may be empty.
    Folder,
}

impl Ref {
    pub fn parse(text: &str, kind: Kind, project: Option<&str>, org: Option<&str>) -> Option<Ref> {
        let folder = kind == Kind::Folder;
        let colon = text.find(':').filter(|colon| text.find('/').is_none_or(|slash| *colon < slash));
        let (org, project, text) = if let Some(colon) = colon {
            if project.is_some() || colon == 0 {
                return None;
            }
            (org.map(String::from), Some(text[..colon].to_string()), &text[colon + 1..])
        } else if let Some(project) = project {
            let (owner, name) = split_project(project, org)?;
            (owner, Some(name), text)
        } else {
            let (owner, path) = text.split_once('/').unwrap_or((text, ""));
            let whole = !path.is_empty() || (folder && !text.contains('/'));
            if owner.is_empty() || owner.contains('@') || !whole || org.is_some_and(|org| org != owner) {
                return None;
            }
            (Some(owner.to_string()), None, path)
        };
        let (path, version) = match text.split_once('@') {
            Some((path, version)) => (path, Some(version)),
            None => (text, None),
        };
        if !(folder && path.is_empty()) && !is_path(path) {
            return None;
        }
        if version.is_some_and(|v| kind != Kind::Version || v.is_empty() || v.contains(['@', ':', '/'])) {
            return None;
        }
        Some(Ref { org, project, name: path.to_string(), version: version.map(String::from) })
    }
}

/// Whether `path` is a model's path in its scope.
pub fn is_path(path: &str) -> bool {
    path.split('/').all(|part| !matches!(part, "" | "." | "..") && !part.contains([':', '@']))
}

/// `model@number` or `project:model@number`, without the version when there's none.
pub fn model(org: &str, project: Option<&str>, name: &str) -> String {
    match project {
        None => format!("{org}/{name}"),
        Some(project) => format!("{project}:{name}"),
    }
}
