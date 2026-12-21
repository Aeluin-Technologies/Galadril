//! Read-only operator mounts for isolated acquisition workloads.

use std::collections::BTreeMap;
use std::fs::File;
use std::io::Read;
use std::path::Path;

use anyhow::{Result, ensure};
use secrecy::zeroize::Zeroizing;

use crate::domain::source_policy::SourcePolicy;

const POLICY: &str = "/run/acquisition/policy.json";
const KEYS: &str = "/run/acquisition/keys";
const POLICY_LIMIT: u64 = 2 * 1024 * 1024;

type WorkerKeys = BTreeMap<String, Zeroizing<[u8; 32]>>;

/// Keys stay out of tenant state, audit records and GraphQL objects. A
/// missing mount disables dispatch while leaving public discovery available.
pub(super) fn load() -> Result<(SourcePolicy, WorkerKeys)> {
    let Some(path) = std::env::var_os("GALADRIL_ACQUISITION_POLICY_FILE")
    else {
        return Ok((
            SourcePolicy::parse(
                br#"{"version":1,"connections":[],"plugins":[]}"#,
            )?,
            WorkerKeys::new(),
        ));
    };
    ensure!(path == POLICY, "Invalid acquisition mount");
    let file = File::open(POLICY)?;
    ensure!(file.metadata()?.is_file(), "Invalid acquisition policy");
    let mut buffer = Vec::new();
    let size = file.take(POLICY_LIMIT + 1).read_to_end(&mut buffer)?;
    ensure!(
        u64::try_from(size)? <= POLICY_LIMIT,
        "Oversize acquisition policy"
    );
    let policy = SourcePolicy::parse(&buffer)?;
    let mut keys = WorkerKeys::new();
    for connection in &policy.connections {
        if !keys.contains_key(&connection.worker) {
            let mut file =
                File::open(Path::new(KEYS).join(&connection.worker))?;
            let metadata = file.metadata()?;
            ensure!(
                metadata.is_file() && metadata.len() == 32,
                "Invalid worker key"
            );
            let mut bytes = Zeroizing::new([0u8; 32]);
            file.read_exact(&mut *bytes)?;
            keys.insert(connection.worker.clone(), bytes);
        }
    }
    Ok((policy, keys))
}
