//! Operator-approved bindings are issued only after live Gateway checks.
use std::path::Path;

use anyhow::Result;
use galadril_execution_protocol::Key;
use galadril_execution_protocol::client::{Approval, Delegation};

pub(super) enum Work {
    Inspect,
    Compile,
}

/// Bind the live action and exact payload to the operator-approved worker.
pub(super) async fn delegate(
    work: Work,
    tenant: &str,
    action: Vec<u8>,
    input: [u8; 32],
) -> Result<Delegation> {
    let tenant = tenant.to_owned();
    tokio::task::spawn_blocking(move || {
        let (file, service, profile) = match work {
            Work::Inspect => {
                ("/etc/execution/verdict.json", "gateway", "verdict.v1")
            },
            Work::Compile => (
                "/etc/execution/workspace.json",
                "document-compiler",
                "workspace.v1",
            ),
        };
        Approval::load(Path::new(file), service, profile)?.issue(
            &Key::load(Path::new("/run/credentials/authority"))?,
            &tenant,
            &action,
            input,
        )
    })
    .await?
}
