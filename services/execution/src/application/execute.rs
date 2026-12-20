//! A cancelled caller cannot cancel ownership of the reservation.
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use anyhow::{Context, Result, ensure};
use tokio::sync::{Semaphore, oneshot};

// Include detached cleanup even when the gRPC request was cancelled.
static OWNERS: Semaphore = Semaphore::const_new(8);
use tokio::time::{sleep, timeout};

use crate::domain::{Budget, Lease, Termination, Ticket};

#[async_trait::async_trait]
pub(crate) trait Persistence: Send + Sync {
    async fn reserve(&self, ticket: &Ticket, now: u64) -> Result<Lease>;
    async fn begin(
        &self,
        lease: &Lease,
        ticket: &Ticket,
        now: u64,
    ) -> Result<()>;
    async fn finish(&self, lease: &Lease, evidence: Termination)
    -> Result<()>;
}

#[async_trait::async_trait]
pub(crate) trait Revocation: Send + Sync {
    async fn check(&self, ticket: &Ticket, now: u64) -> Result<()>;
}

/// Implementations own reaping independently of transport cancellation.
/// A subsequent fence must run after all earlier accepted operations.
#[async_trait::async_trait]
pub(crate) trait Provisioner: Send + Sync {
    async fn run(&self, lease: &Lease, input: Vec<u8>) -> Result<Vec<u8>>;
    async fn fence(&self, lease: &Lease) -> Result<Termination>;
}

pub(crate) struct ResultFrame {
    pub granted: Budget,
    pub output: Vec<u8>,
}

pub(crate) struct Control {
    pub store: Arc<dyn Persistence>,
    pub provisioner: Arc<dyn Provisioner>,
    pub revocation: Arc<dyn Revocation>,
}

fn now() -> Result<u64> {
    Ok(SystemTime::now()
        .duration_since(UNIX_EPOCH)?
        .as_millis()
        .try_into()?)
}

impl Control {
    pub async fn run(
        self: &Arc<Self>,
        ticket: Ticket,
        input: Vec<u8>,
    ) -> Result<ResultFrame> {
        ticket.validate(now()?)?;
        let permit = OWNERS.try_acquire()?;
        let (mut client, reply) = oneshot::channel();
        let owner = Arc::clone(self);
        let task = tokio::spawn(async move {
            let _permit = permit;
            let result = owner.supervise(&ticket, input, &mut client).await;
            if client.send(result).is_err() {
                tracing::info!(event.name = "execution.caller.disconnected");
            }
        });
        let result = reply.await.context("Supervisor unavailable")?;
        task.await?;
        result
    }

    async fn live(&self, ticket: &Ticket) -> Result<()> {
        timeout(
            Duration::from_secs(1),
            self.revocation.check(ticket, now()?),
        )
        .await??;
        ticket.validate(now()?)
    }

    async fn supervise(
        &self,
        ticket: &Ticket,
        input: Vec<u8>,
        client: &mut oneshot::Sender<Result<ResultFrame>>,
    ) -> Result<ResultFrame> {
        self.live(ticket).await?;
        ensure!(!client.is_closed(), "Client gone");
        let lease = self.store.reserve(ticket, now()?).await?;
        let result = self.exchange(ticket, &lease, input, client).await;
        self.reconcile(&lease).await?;
        let output = result?;
        self.live(ticket).await?;
        Ok(ResultFrame {
            granted: lease.slot.budget,
            output,
        })
    }

    async fn exchange(
        &self,
        ticket: &Ticket,
        lease: &Lease,
        input: Vec<u8>,
        client: &mut oneshot::Sender<Result<ResultFrame>>,
    ) -> Result<Vec<u8>> {
        self.live(ticket).await?;
        self.store.begin(lease, ticket, now()?).await?;
        let remaining =
            ticket.expires.checked_sub(now()?).context("Expired")?;
        let monitor = async {
            loop {
                sleep(Duration::from_millis(200)).await;
                self.live(ticket).await?;
            }
        };
        tokio::select! {
            biased;
            () = client.closed() => anyhow::bail!("Cancelled"),
            () = sleep(Duration::from_millis(remaining)) => anyhow::bail!("Expired"),
            failure = monitor => failure,
            result = self.provisioner.run(lease,input) => result,
        }
    }

    pub async fn reconcile(&self, lease: &Lease) -> Result<()> {
        let evidence =
            timeout(Duration::from_secs(5), self.provisioner.fence(lease))
                .await
                .context("Unconfirmed exit")??;
        self.store.finish(lease, evidence).await
    }
}
