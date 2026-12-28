//! What a tenant's keys may do (047, D305): its buckets, the guards that close folders of them
//! to writes, and the grants that open a folder below a guard.

use std::collections::{HashMap, HashSet};

use serde::{Deserialize, Serialize};

/// A folder of a bucket (`""`: all of it) closed to writes without a grant.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Guard {
    /// Empty, or ends in `/`.
    pub prefix: String,
    /// Whether deletes go through, without a grant. If not, the guard takes uploads of new
    /// objects only: no deletes and no copies, even with a grant.
    pub allow_delete: bool,
    /// What a refused client is told. `{folder}` is the guard's prefix and the key's next
    /// path segment.
    pub message: String,
}

#[derive(Debug, Clone)]
pub struct Bucket {
    pub name: String,
    pub upstream_name: String,
    /// Another name it's reached by (D172).
    pub alias: Option<String>,
    pub created_at: f64,
    pub guards: Vec<Guard>,
}

#[derive(Debug, Clone)]
pub struct Grant {
    pub id: String,
    /// None: everyone in the tenant.
    pub principal: Option<String>,
}

#[derive(Debug, Default)]
pub struct Tenant {
    pub id: String,
    /// Seconds; None: keys may live forever.
    pub key_max_ttl: Option<i64>,
    pub principals: HashSet<String>,
    pub buckets: HashMap<String, Bucket>,
    /// By bucket name, then by prefix, which ends in `/`.
    pub grants: HashMap<String, HashMap<String, Vec<Grant>>>,
}

/// What a request does to an object.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Write {
    /// PutObject, or a call of a multipart upload other than aborting it.
    Upload,
    AbortUpload,
    Delete,
    /// A copy onto the key, or anything else.
    Other,
}

impl Write {
    pub fn of(method: &str, abort: bool, copy: bool) -> Self {
        match method {
            "PUT" | "POST" if !copy => Write::Upload,
            "DELETE" if abort && !copy => Write::AbortUpload,
            "DELETE" => Write::Delete,
            _ => Write::Other,
        }
    }
}

#[derive(Debug, PartialEq)]
pub enum Decision {
    /// Allowed, by these grants (none: nothing guards the key).
    Allowed(Vec<String>),
    /// Refused for want of a grant, with this message.
    NoGrant(String),
    /// Refused whatever is granted.
    Never(String),
}

impl Tenant {
    /// The bucket called `name`, or the one whose alias it is.
    pub fn bucket(&self, name: &str) -> Option<&Bucket> {
        self.buckets.get(name).or_else(|| self.buckets.values().find(|b| b.alias.as_deref() == Some(name)))
    }

    /// A grant of `principal` for `key` below `guard`: the one that's there first in the path.
    fn grant(&self, bucket: &str, guard: &Guard, principal: &str, key: &str) -> Option<&Grant> {
        let grants = self.grants.get(bucket)?;
        let find =
            |prefix: &str| grants.get(prefix)?.iter().find(|g| g.principal.as_deref().is_none_or(|p| p == principal));
        let folders = key.match_indices('/').map(|(i, _)| &key[..=i]).filter(|f| f.starts_with(&guard.prefix));
        if !guard.allow_delete {
            // Only what is inside the folder.
            return folders.filter(|f| f.len() < key.len()).find_map(find);
        }
        // The folder itself too, with or without its slash.
        folders.map(find).find(Option::is_some).flatten().or_else(|| find(&format!("{key}/")))
    }

    /// Whether `principal` may write `key` of `bucket`: every guard over it needs a grant.
    pub fn write(&self, bucket: &Bucket, principal: &str, key: &str, write: Write) -> Decision {
        let mut used = Vec::new();
        for guard in bucket.guards.iter().filter(|g| key.starts_with(&g.prefix)) {
            match write {
                Write::Delete | Write::AbortUpload if guard.allow_delete => continue,
                Write::Delete | Write::Other if !guard.allow_delete => return Decision::Never(guard.refusal(key)),
                _ => {}
            }
            match self.grant(&bucket.name, guard, principal, key) {
                Some(grant) => used.push(grant.id.clone()),
                None => return Decision::NoGrant(guard.refusal(key)),
            }
        }
        Decision::Allowed(used)
    }
}

impl Bucket {
    /// Why DeleteObjects is refused, if it is. Its keys are in its body, so one folder closed to
    /// deletes closes the bucket to it.
    pub fn no_multi_delete(&self) -> Option<String> {
        self.guards.iter().find(|g| !g.allow_delete).map(|g| g.refusal(&g.prefix))
    }
}

impl Guard {
    fn refusal(&self, key: &str) -> String {
        if self.message.is_empty() {
            return "Access Denied".into();
        }
        let next = key.strip_prefix(&self.prefix).unwrap_or("").split('/').next().unwrap_or("");
        self.message.replace("{folder}", &format!("{}{next}", self.prefix))
    }
}

#[cfg(test)]
mod tests {
    use regex::Regex;

    use super::*;

    const ULID: &str = "01JD3KQ8000000000000000000";
    const OTHER: &str = "01JD3KQ8000000000000000001";
    const ME: &str = "org:1/user:7";
    const MODELS_REFUSED: &str = "flock-models is written through flock models push";

    fn tenant() -> Tenant {
        let mut tenant = Tenant { id: "org:1".into(), ..Default::default() };
        let mut bucket = |name: &str, alias: Option<&str>, guards: Vec<Guard>| {
            tenant.buckets.insert(
                name.into(),
                Bucket {
                    name: name.into(),
                    upstream_name: format!("00001-{name}"),
                    alias: alias.map(Into::into),
                    created_at: 1.0,
                    guards,
                },
            );
        };
        bucket(
            "flock-models",
            None,
            vec![Guard { prefix: "".into(), allow_delete: false, message: MODELS_REFUSED.into() }],
        );
        bucket(
            "flock-datasets",
            Some("00001-flock-datasets"),
            vec![Guard {
                prefix: "-projects/".into(),
                allow_delete: true,
                message: "{folder}/ isn't a project of this org".into(),
            }],
        );
        bucket("own", None, vec![]);
        let mut grant = |bucket: &str, prefix: String, principal: Option<&str>| {
            tenant
                .grants
                .entry(bucket.into())
                .or_default()
                .entry(prefix.clone())
                .or_default()
                .push(Grant { id: prefix, principal: principal.map(Into::into) });
        };
        grant("flock-models", format!("m/u/{ULID}/"), Some(ME));
        grant("flock-models", format!("a/b/u/{ULID}/"), Some(ME));
        grant("flock-models", format!("m/u/{OTHER}/"), Some("org:1/user:8"));
        grant("flock-datasets", "-projects/5/".into(), None);
        grant("flock-datasets", "-projects/12/".into(), None);
        tenant
    }

    /// The rules before guards (D97, D160), with the uploads and projects `tenant` grants:
    /// the message a write is refused with.
    fn before(bucket: &str, method: &str, abort: bool, copy: bool, key: &str) -> Option<String> {
        if bucket == "flock-models" {
            let upload = Regex::new(r"(?s)\A(.+?)/u/([0-9A-HJKMNP-TV-Z]{26})/.+\z").unwrap();
            let allowed = method == "PUT" || method == "POST" || (method == "DELETE" && abort);
            let open = upload.captures(key).filter(|_| allowed && !copy).is_some_and(|found| {
                // (model folder, upload) of this user
                [("m", ULID), ("a/b", ULID)].contains(&(&found[1], &found[2]))
            });
            return (!open).then(|| MODELS_REFUSED.into());
        }
        if bucket == "flock-datasets" && !key.is_empty() && method != "DELETE" {
            let project = Regex::new(r"(?s)\A-projects/(?:([0-9]{1,18})(?:/|\n?\z))?").unwrap();
            let found = project.captures(key)?;
            let pk = found.get(1).and_then(|m| m.as_str().parse::<i64>().ok());
            if !pk.is_some_and(|pk| [5, 12].contains(&pk)) {
                let folder: Vec<&str> = key.splitn(3, '/').take(2).collect();
                return Some(format!("{}/ isn't a project of this org", folder.join("/")));
            }
        }
        None
    }

    #[test]
    fn guards_answer_as_the_rules_before_them() {
        let tenant = tenant();
        let mut keys: Vec<String> = [
            "-projects",
            "-projects/",
            "-projects//",
            "-projects//x",
            "-projects/5",
            "-projects/5/",
            "-projects/5//x",
            "-projects/5/x",
            "-projects/5/a/b/c",
            "-projects/5/../6/x",
            "-projects/6/../5/x",
            "-projects/6",
            "-projects/6/x",
            "-projects/51/x",
            "-projects/5x/x",
            "-projects/5\nx/x",
            "-projects/12/x",
            "-projects/1234567890123456789/x",
            "-projects/x/5/x",
            "-projects/-5/x",
            "-projects/ 5/x",
            "-projects/5%2Fx",
            "-projects/%2e%2e/x",
            "-projectsx/5/x",
            "-Projects/6/x",
            "x-projects/6/x",
            "x/-projects/6/x",
            "/-projects/6/x",
            "./-projects/6/x",
            "../-projects/6/x",
            "a",
            "a/",
            "/",
            "//",
            "\n",
        ]
        .map(String::from)
        .into();
        for ulid in [ULID, OTHER, "01JD3KQ8000000000000000002", "01jd3kq8000000000000000000", "01JD3KQ8", "x"] {
            for model in ["m", "a/b", "b", "a", "M", "", "/m", "m/", "../m", "-projects/5"] {
                for rest in ["", "/", "//", "/x", "/x/y", "/../x", "/\n", "x/x", "\n/x"] {
                    keys.push(format!("{model}/u/{ulid}{rest}"));
                }
            }
            keys.push(format!("u/{ulid}/x"));
            keys.push(format!("m/{ulid}/x"));
            keys.push(format!("m/u/u/{ulid}/x"));
            keys.push(format!("m/u/{ulid}/u/{ULID}/x"));
            keys.push(format!("m/u/{ULID}/u/{ulid}/x"));
        }
        let mut allowed = 0;
        for key in &keys {
            for bucket in ["flock-models", "flock-datasets", "own"] {
                for method in ["PUT", "POST", "DELETE", "PATCH"] {
                    for (abort, copy) in [(false, false), (true, false), (false, true), (true, true)] {
                        let decision = tenant.write(&tenant.buckets[bucket], ME, key, Write::of(method, abort, copy));
                        let now = match decision {
                            Decision::Allowed(_) => None,
                            Decision::NoGrant(m) | Decision::Never(m) => Some(m),
                        };
                        allowed += usize::from(now.is_none() && bucket != "own");
                        assert_eq!(
                            now,
                            before(bucket, method, abort, copy, key),
                            "{bucket} {method} abort={abort} copy={copy} {key:?}"
                        );
                    }
                }
            }
        }
        assert!(allowed > 100);
    }

    /// Two spellings the regexes took for project 5's folder, and no grant covers.
    #[test]
    fn a_project_folder_has_one_spelling() {
        let tenant = tenant();
        for key in ["-projects/05/x", "-projects/5\n"] {
            assert_eq!(before("flock-datasets", "PUT", false, false, key), None);
            let decision = tenant.write(&tenant.buckets["flock-datasets"], ME, key, Write::Upload);
            assert!(matches!(decision, Decision::NoGrant(_)), "{key:?}");
        }
    }

    #[test]
    fn multi_delete() {
        let tenant = tenant();
        assert_eq!(tenant.buckets["flock-models"].no_multi_delete().as_deref(), Some(MODELS_REFUSED));
        assert_eq!(tenant.buckets["flock-datasets"].no_multi_delete(), None);
        assert_eq!(tenant.buckets["own"].no_multi_delete(), None);
    }

    #[test]
    fn grants_name_who_and_what() {
        let mut tenant = tenant();
        let key = format!("m/u/{ULID}/x");
        let write = |t: &Tenant, who: &str, key: &str| t.write(&t.buckets["flock-models"], who, key, Write::Upload);
        assert_eq!(write(&tenant, ME, &key), Decision::Allowed(vec![format!("m/u/{ULID}/")]));
        assert_eq!(write(&tenant, "org:1/user:8", &key), Decision::NoGrant(MODELS_REFUSED.into()));
        assert_eq!(write(&tenant, "org:1/user:77", &key), Decision::NoGrant(MODELS_REFUSED.into()));
        // A guard in a guard needs a grant of its own.
        tenant.buckets.get_mut("flock-models").unwrap().guards.push(Guard {
            prefix: format!("m/u/{ULID}/in/"),
            allow_delete: true,
            message: String::new(),
        });
        assert_eq!(write(&tenant, ME, &format!("m/u/{ULID}/in/x/y")), Decision::NoGrant("Access Denied".into()));
        assert!(matches!(write(&tenant, ME, &key), Decision::Allowed(_)));
    }

    #[test]
    fn buckets_by_alias() {
        let tenant = tenant();
        assert_eq!(tenant.bucket("00001-flock-datasets").unwrap().name, "flock-datasets");
        assert!(tenant.bucket("00001-flock-models").is_none());
    }
}
