//! Real TCP, credentials, controller, filesystem journal and missing Unix
//! socket. A failed dispatch must retain its reservation across a cold start.
use std::fs::write;
use std::path::Path;
use std::sync::Arc;

use anyhow::{Context, Result};
use galadril_execution_protocol::client::{Approval, Client};
use galadril_execution_protocol::digest;
use galadril_execution_protocol::proto::RunRequest;
use galadril_execution_protocol::proto::execution_client::ExecutionClient;
use galadril_execution_protocol::proto::execution_server::ExecutionServer;
use tokio::net::TcpListener;
use tokio_stream::wrappers::TcpListenerStream;
use tonic::Code;
use uuid::Uuid;

use super::{Control, Endpoint};
use crate::adapters::journal::{Denials, Journal, read};
use crate::adapters::local::Local;
use crate::bootstrap::identities;
use crate::domain::{Budget, Policy, Profile, Slot};

fn policy() -> Policy {
    let budget = Budget {
        cpu_millis: 500,
        memory_bytes: 4096,
        scratch_bytes: 0,
    };
    Policy {
        per_service: 1,
        per_tenant: 1,
        capacity: budget,
        slots: vec![Slot {
            name: "test".into(),
            service: "gateway".into(),
            profile: Profile::Verdict,
            artifact: [1; 32],
            budget,
        }],
    }
}

fn ephemeral_key(path: &Path) -> Result<()> {
    use std::io::Read;
    let mut bytes = [0; 32];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    write(path, bytes)?;
    Ok(())
}

#[test]
fn shared_secrets_cannot_collapse_two_services_into_one() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path();
    let mut settings = policy();
    let mut second = settings.slots.first().context("missing slot")?.clone();
    second.name = "independent".into();
    second.service = "other".into();
    settings.slots.push(second);
    let auth = path.join("authority");
    let caller = path.join("caller-gateway");
    let other = path.join("caller-other");
    ephemeral_key(&auth)?;
    ephemeral_key(&other)?;
    write(&caller, [0; 32])?;
    assert!(identities(path, &settings).is_err());
    std::fs::copy(&auth, &caller)?;
    assert!(identities(path, &settings).is_err());
    std::fs::copy(&other, &caller)?;
    assert!(identities(path, &settings).is_err());
    ephemeral_key(&caller)?;
    let (_, callers) = identities(path, &settings)?;
    assert_eq!(callers.len(), 2);
    Ok(())
}

#[tokio::test]
async fn unauthenticated_requests_never_charge_and_uncertain_dispatch_stays_charged()
-> Result<()> {
    let dir = tempfile::tempdir()?;
    let path = dir.path();
    let caller = path.join("caller-gateway");
    let denials = path.join("revoked.json");
    ephemeral_key(&path.join("authority"))?;
    ephemeral_key(&caller)?;
    write(&denials, b"[]")?;
    let (authority, callers) = identities(path, &policy())?;
    let approval = path.join("approval.json");
    write(
        &approval,
        serde_json::to_vec(&serde_json::json!({
            "service":"gateway","profile":"verdict.v1","artifact":vec![1;32],
            "cpu_millis":500,"memory_bytes":4096,"scratch_bytes":0,"lifetime_ms":10000,
        }))?,
    )?;
    let approval = Approval::load(&approval, "gateway", "verdict.v1")?;
    let input = Uuid::new_v4().as_bytes().to_vec();
    let issue =
        || approval.issue(&authority, "tenant", b"admitted", digest(&input));
    let grant = issue()?;
    let foreign = issue()?;
    let altered = issue()?;
    let (journal, _) = Journal::open(path, policy())?;
    let store = Arc::new(journal);
    let control = Arc::new(Control {
        revocation: Arc::new(Denials(denials, Arc::clone(&store))),
        store,
        provisioner: Arc::new(Local(path.to_path_buf())),
    });
    let endpoint = Endpoint {
        control,
        authority,
        callers,
    };
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let address = format!("http://{}", listener.local_addr()?);
    let (shutdown, stopped) = tokio::sync::oneshot::channel::<()>();
    let service = tokio::spawn(
        tonic::transport::Server::builder()
            .add_service(ExecutionServer::new(endpoint))
            .serve_with_incoming_shutdown(
                TcpListenerStream::new(listener),
                async move {
                    drop(stopped.await);
                },
            ),
    );
    let mut anonymous = ExecutionClient::connect(address.clone()).await?;
    let status = anonymous
        .run(RunRequest::default())
        .await
        .err()
        .context("missing rejection")?;
    assert_eq!(status.code(), Code::PermissionDenied);
    let client =
        Client::connect(&address, "gateway", "verdict.v1", &caller).await?;
    assert!(client.run("other", foreign, input.clone()).await.is_err());
    assert!(client.run("tenant", altered, vec![1]).await.is_err());
    let disk = || read::<crate::domain::Ledger>(&path.join("ledger.json"));
    assert!(disk()?.active.is_empty());
    assert!(client.run("tenant", grant, input).await.is_err());
    assert_eq!(disk()?.active.len(), 1);
    drop((anonymous, client));
    shutdown
        .send(())
        .map_err(|()| anyhow::anyhow!("server stopped"))?;
    service.await??;
    let (_, pending) = Journal::open(path, policy())?;
    let lease = pending.first().context("lost reservation")?;
    assert!(lease.is_running());
    assert_eq!(lease.tenant, "tenant");
    Ok(())
}
