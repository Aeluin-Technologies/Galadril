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

pub(super) async fn send(socket: &mut UnixStream, bytes: &[u8]) -> Result<()> {
    socket.write_u32(bytes.len().try_into()?).await?;
    socket.write_all(bytes).await?;
    Ok(())
}

pub(super) struct Local(pub PathBuf);

impl Local {
    pub(super) async fn ready(&self, slots: &[Slot]) -> Result<()> {
        tokio::time::timeout(Duration::from_secs(60), async {
            for slot in slots {
                let path = self.0.join(&slot.name).join("worker.sock");
                loop {
                    match UnixStream::connect(&path).await {
                        Ok(stream) => {
                            ensure!(
                                stream.peer_cred()?.uid() == 1000,
                                "Invalid supervisor"
                            );
                            let operation = Uuid::new_v4();
                            let header = Dispatch {
                                slot: slot.clone(),
                                operation,
                                input: None,
                            };
                            let mut stream = stream;
                            send(&mut stream, &serde_json::to_vec(&header)?)
                                .await?;
                            let evidence: Termination =
                                serde_json::from_slice(
                                    &receive(&mut stream, 512).await?,
                                )?;
                            ensure!(
                                evidence.id == operation &&
                                    evidence.reaped &&
                                    evidence.empty &&
                                    evidence.disposed,
                                "Unready slot"
                            );
                            break;
                        },
                        Err(err)
                            if matches!(
                                err.kind(),
                                std::io::ErrorKind::NotFound |
                                    std::io::ErrorKind::ConnectionRefused
                            ) =>
                        {
                            tokio::time::sleep(Duration::from_millis(100))
                                .await
                        },
                        Err(err) => return Err(err.into()),
                    }
                }
            }
            Ok::<_, anyhow::Error>(())
        })
        .await?
    }

    async fn connect(&self, lease: &Lease, fence: bool) -> Result<UnixStream> {
        let path = self.0.join(&lease.slot.name).join("worker.sock");
        let mut socket = UnixStream::connect(path).await?;
        ensure!(
            socket.peer_cred()?.uid() == 1000,
            "Wrong supervisor identity"
        );
        let header = Dispatch {
            slot: lease.slot.clone(),
            operation: lease.id,
            input: (!fence).then_some(lease.input),
        };
        send(&mut socket, &serde_json::to_vec(&header)?).await?;
        Ok(socket)
    }
}

#[async_trait::async_trait]
impl Provisioner for Local {
    async fn run(&self, lease: &Lease, input: Vec<u8>) -> Result<Vec<u8>> {
        let mut socket = self.connect(lease, false).await?;
        send(&mut socket, &input).await?;
        ensure!(socket.read_u8().await? == 1, "Worker failed");
        receive(&mut socket, MAX_RPC).await
    }

    async fn fence(&self, lease: &Lease) -> Result<Termination> {
        let mut socket = self.connect(lease, true).await?;
        Ok(serde_json::from_slice(&receive(&mut socket, 512).await?)?)
    }
}
