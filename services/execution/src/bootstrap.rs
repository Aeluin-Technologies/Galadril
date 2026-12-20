//! Composition root of the private controller. Bind the transport only after
//! all trusted slots and all outstanding leases have been reconciled.
use std::collections::BTreeMap;
use std::net::SocketAddr;
use std::path::Path;
use std::sync::Arc;

use anyhow::{Result, ensure};
use galadril_execution_protocol::Key;

use crate::adapters::grpc;
use crate::adapters::journal::{Denials, Journal, read};
use crate::adapters::local::Local;
use crate::application::{Admission, Control};
use crate::domain::Policy;

/// The same service may own several slots, but a key must never cross
/// identity boundaries or grant caller access to the issuer credential.
pub(crate) fn identities(
    keys: &Path,
    policy: &Policy,
) -> Result<(Key, BTreeMap<String, Key>)> {
    let authority = Key::load(&keys.join("authority"))?;
    let mut callers = BTreeMap::new();
    for slot in &policy.slots {
        if callers.contains_key(&slot.service) {
            continue;
        }
        let caller =
            Key::load(&keys.join(format!("caller-{}", slot.service)))?;
        authority.require_distinct(&caller)?;
        for other in callers.values() {
            caller.require_distinct(other)?;
        }
        callers.insert(slot.service.clone(), caller);
    }
    Ok((authority, callers))
}

/// Reject an external listener outside the authenticated ambient mesh.
fn listener(address: &str, mesh: Option<&str>) -> Result<SocketAddr> {
    let bind: SocketAddr = address.parse()?;
    ensure!(
        bind.ip().is_loopback() || mesh == Some("ambient"),
        "Private mesh required"
    );
    Ok(bind)
}

/// Paths from the operator must be validated before any socket or key lookup.
fn read_policy(path: &Path) -> Result<Policy> {
    let policy: Policy = read(path)?;
    policy.validate()?;
    Ok(policy)
}

/// Open exactly one writer and retire all outstanding work before serving.
pub(crate) async fn recover(
    directory: &Path,
    denials: &Path,
    policy: Policy,
    provisioner: Local,
) -> Result<Arc<Control>> {
    let admission = Admission::new(&policy);
    let (store, pending) = Journal::open(directory, policy)?;
    let store = Arc::new(store);
    let control = Arc::new(Control {
        admission,
        revocation: Arc::new(Denials(
            denials.to_path_buf(),
            Arc::clone(&store),
        )),
        store,
        provisioner: Arc::new(provisioner),
    });
    for lease in pending {
        control.reconcile(&lease).await?;
    }
    Ok(control)
}

/// Do not expose a deployment until its credentials and runtime agree.
async fn controller(bind: SocketAddr) -> Result<()> {
    let policy = read_policy(Path::new("/etc/execution/policy.json"))?;
    let (authority, callers) =
        identities(Path::new("/run/credentials"), &policy)?;
    let provisioner = Local("/run/slots".into());
    provisioner.ready(&policy.slots).await?;
    let control = recover(
        Path::new("/var/lib/execution"),
        Path::new("/etc/execution/revoked.json"),
        policy,
        provisioner,
    )
    .await?;
    grpc::serve(bind, control, authority, callers).await
}

/// Acquire the exclusive journal, then recover before admitting new calls.
pub(crate) async fn serve() -> Result<()> {
    let bind = listener(
        &std::env::var("EXECUTION_BIND")?,
        std::env::var("EXECUTION_MESH").ok().as_deref(),
    )?;
    controller(bind).await
}

#[cfg(test)]
mod tests {
    use super::listener;

    /// A malformed policy cannot open an empty or unbounded pool.
    #[test]
    fn policy_paths_are_checked_before_setup() -> anyhow::Result<()> {
        let directory = tempfile::tempdir()?;
        let path = directory.path().join("policy.json");
        assert!(super::read_policy(&path).is_err());
        let budget = serde_json::json!({"cpu_millis":500,"memory_bytes":4096,"scratch_bytes":0});
        for count in [0, 1] {
            let policy = serde_json::json!({
                "per_tenant":count,"per_service":1,"capacity":budget,
                "slots":[{"name":"one","service":"host","profile":"verdict.v1","artifact":vec![1;32],"budget":budget}]
            });
            std::fs::write(&path, serde_json::to_vec(&policy)?)?;
            assert_eq!(super::read_policy(&path).is_ok(), count == 1);
        }
        Ok(())
    }

    /// A bind error must never silently select an unrestricted listener.
    #[test]
    fn only_a_mesh_listener_may_leave_loopback() {
        assert!(listener("127.0.0.1:50071", None).is_ok());
        assert!(listener("[::1]:50071", None).is_ok());
        assert!(listener("0.0.0.0:50071", None).is_err());
        assert!(listener("[::]:50071", Some("disabled")).is_err());
        assert!(listener("0.0.0.0:50071", Some("ambient")).is_ok());
        assert!(listener("", Some("ambient")).is_err());
    }
}
