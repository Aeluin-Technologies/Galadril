//! Carry the inbound authorization window only within the current async task.
//! A nested Ray call receives the remaining time, never a fresh effect window.

use std::time::Duration;

use anyhow::{Context, Result, ensure};
use tokio::time::Instant;

tokio::task_local! {
    static DEADLINE: Instant;
}

pub(super) async fn within<F: Future>(
    deadline: Instant,
    work: F,
) -> F::Output {
    DEADLINE.scope(deadline, work).await
}

pub(super) fn ray_deadline() -> Result<i64> {
    let now = chrono::Utc::now().timestamp_millis();
    let transport_limit = Duration::from_secs(90);
    let remaining = DEADLINE
        .try_with(|deadline| {
            deadline.saturating_duration_since(Instant::now())
        })
        .map_or(transport_limit, |window| window.min(transport_limit));
    let millis = i64::try_from(remaining.as_millis())?;
    ensure!(millis > 0, "Expired model deadline");
    now.checked_add(millis).context("Invalid model deadline")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn nested_scope_cannot_dispatch_an_expired_call() {
        within(Instant::now(), async {
            assert!(ray_deadline().is_err());
        })
        .await;
        assert!(ray_deadline().is_ok());
    }
}
