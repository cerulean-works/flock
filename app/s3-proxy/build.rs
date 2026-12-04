//! Embeds the highest migration number of this release (`app/api/src/db/migrations`), which the
//! proxy registers in `flock_instances` as the migrations it knows (D147), as a Python worker
//! of the same release would. `FLOCK_MIGRATIONS_DIR` overrides where they are.
use std::path::PathBuf;

fn main() {
    let dir = std::env::var("FLOCK_MIGRATIONS_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("../api/src/db/migrations"));
    println!("cargo:rerun-if-changed={}", dir.display());
    println!("cargo:rerun-if-env-changed=FLOCK_MIGRATIONS_DIR");
    println!("cargo:rerun-if-env-changed=FLOCK_COMMIT");
    let last = std::fs::read_dir(&dir)
        .unwrap_or_else(|e| panic!("can't read the migrations in {}: {e}", dir.display()))
        .filter_map(|entry| {
            let name = entry.ok()?.file_name().into_string().ok()?;
            if !name.ends_with(".sql") {
                return None;
            }
            name.get(..4)?.parse::<u32>().ok()
        })
        .max()
        .unwrap_or(0);
    println!("cargo:rustc-env=FLOCK_LAST_MIGRATION={last}");
}
