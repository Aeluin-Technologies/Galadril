//! One private Unix socket per independently provisioned Linux container.
use std::path::PathBuf;
use std::time::Duration;

use anyhow::{Result, ensure};
use galadril_execution_protocol::MAX_RPC;
use serde::{Deserialize, Serialize};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use uuid::Uuid;

use crate::application::Provisioner;
use crate::domain::{Lease, Slot, Termination};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Dispatch {
    pub slot: Slot,
    pub operation: Uuid,
    pub input: Option<[u8; 32]>,
}

/// Check the wire length before allocating any payload buffer.
pub(super) async fn receive(
    socket: &mut UnixStream,
    limit: usize,
) -> Result<Vec<u8>> {
    let len = usize::try_from(socket.read_u32().await?)?;
    ensure!(len <= limit, "Oversized frame");
    let mut buffer = vec![0; len];
    socket.read_exact(&mut buffer).await?;
    Ok(buffer)
}

/// Prefix one frame with its checked network-order length.
pub(super) async fn send(socket: &mut UnixStream, bytes: &[u8]) -> Result<()> {
    socket.write_u32(bytes.len().try_into()?).await?;
    socket.write_all(bytes).await?;
    Ok(())
}

/// Slots are pre-provisioned, exclusively owned by this controller.
pub(crate) struct Local(pub PathBuf);

/// Retry only a dependency that is still starting. A policy or identity
/// mismatch terminates bootstrap immediately.
async fn wait_for_slot(path: &std::path::Path) -> Result<UnixStream> {
    loop {
        match UnixStream::connect(path).await {
            Ok(stream) => return Ok(stream),
            Err(err)
                if matches!(
                    err.kind(),
                    std::io::ErrorKind::NotFound |
                        std::io::ErrorKind::ConnectionRefused
                ) =>
            {
                tokio::time::sleep(Duration::from_millis(100)).await
            },
            Err(err) => return Err(err.into()),
        }
    }
}

/// Check the kernel-reported peer identity before sending any bytes.
async fn dispatch(
    mut socket: UnixStream,
    slot: &Slot,
    operation: Uuid,
    input: Option<[u8; 32]>,
) -> Result<UnixStream> {
    ensure!(
        socket.peer_cred()?.uid() == 1000,
        "Wrong supervisor identity"
    );
    let header = Dispatch {
        slot: slot.clone(),
        operation,
        input,
    };
    send(&mut socket, &serde_json::to_vec(&header)?).await?;
    Ok(socket)
}

/// Read a small termination record independently of any worker output.
async fn evidence(mut socket: UnixStream) -> Result<Termination> {
    Ok(serde_json::from_slice(&receive(&mut socket, 512).await?)?)
}

impl Local {
    /// Each configured slot must prove an idle generation before admission.
    pub(crate) async fn ready(&self, slots: &[Slot]) -> Result<()> {
        tokio::time::timeout(Duration::from_secs(60), async {
            for slot in slots {
                self.challenge(slot).await?;
            }
            Ok::<_, anyhow::Error>(())
        })
        .await?
    }

    /// Exercise the private control socket with a fresh, input-free operation.
    async fn challenge(&self, slot: &Slot) -> Result<()> {
        let path = self.0.join(&slot.name).join("worker.sock");
        let stream = wait_for_slot(&path).await?;
        let operation = Uuid::new_v4();
        let proof =
            evidence(dispatch(stream, slot, operation, None).await?).await?;
        proof.confirm(operation)
    }

    /// Data and cleanup connections are serialized by the same slot.
    async fn connect(&self, lease: &Lease, fence: bool) -> Result<UnixStream> {
        let path = self.0.join(&lease.slot.name).join("worker.sock");
        let socket = UnixStream::connect(path).await?;
        dispatch(
            socket,
            &lease.slot,
            lease.id,
            (!fence).then_some(lease.input),
        )
        .await
    }
}

#[async_trait::async_trait]
impl Provisioner for Local {
    /// Exchange one payload with the exact supervisor selected by the ledger.
    async fn run(&self, lease: &Lease, input: Vec<u8>) -> Result<Vec<u8>> {
        let mut socket = self.connect(lease, false).await?;
        send(&mut socket, &input).await?;
        ensure!(socket.read_u8().await? == 1, "Worker failed");
        receive(&mut socket, MAX_RPC).await
    }

    /// Challenge the same serial listener after the data connection closes.
    async fn fence(&self, lease: &Lease) -> Result<Termination> {
        evidence(self.connect(lease, true).await?).await
    }
}

#[cfg(test)]
mod tests {
    use super::{Local, Result, Slot, UnixStream, evidence, send};
    use crate::domain::{Budget, Profile};

    /// A disconnected kernel socket must never pass the startup challenge.
    #[tokio::test]
    async fn closed_peer_and_misdirected_socket_cannot_prove_readiness()
    -> Result<()> {
        let directory = tempfile::tempdir()?;
        let socket = directory.path().join("one");
        std::fs::create_dir(&socket)?;
        let slot = Slot {
            name: "one".into(),
            service: "host".into(),
            profile: Profile::Verdict,
            artifact: [1; 32],
            budget: Budget {
                cpu_millis: 500,
                memory_bytes: 4096,
                scratch_bytes: 0,
            },
        };
        let address = socket.join("worker.sock");
        let listener = tokio::net::UnixListener::bind(&address)?;
        let provisioner = Local(directory.path().to_path_buf());
        let closed = async {
            let (peer, _) = listener.accept().await?;
            drop(peer);
            Ok::<_, anyhow::Error>(())
        };
        let slots = [slot];
        let (result, disconnected) =
            tokio::join!(provisioner.ready(&slots), closed);
        disconnected?;
        assert!(result.is_err());
        let path = directory.path().join("file");
        std::fs::write(&path, b"invalid")?;
        assert!(Local(path).ready(&slots).await.is_err());
        Ok(())
    }

    /// Missing and oversized evidence cannot be interpreted as a refund.
    #[tokio::test]
    async fn proof_transport_rejects_empty_or_oversized_records() -> Result<()>
    {
        for packet in [vec![], vec![0; 513]] {
            let (mut slot, control) = UnixStream::pair()?;
            send(&mut slot, &packet).await?;
            assert!(evidence(control).await.is_err());
        }
        Ok(())
    }
}
