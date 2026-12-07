//! Bounded command handling within a Kafka assignment.

use std::collections::VecDeque;
use std::future::{Future, poll_fn, ready};
use std::num::NonZeroUsize;
use std::pin::Pin;
use std::task::Poll;

#[cfg(test)]
#[path = "../../../../tests/unit/command/dispatch.rs"]
mod tests;

/// One delivery received on the dispatcher's single subscribed topic.
pub trait PartitionDelivery {
    /// Kafka partition whose order must be preserved.
    fn partition(&self) -> i32;

    /// Eager consumer assignment active when the delivery was received.
    fn assignment_epoch(&self) -> u64;
}

struct InFlight<F> {
    partition: i32,
    future: Pin<Box<F>>,
}

async fn completed<F: Future>(active: &mut Vec<InFlight<F>>) -> F::Output {
    let (index, output) = poll_fn(|context| {
        for (index, entry) in active.iter_mut().enumerate() {
            if let Poll::Ready(output) = entry.future.as_mut().poll(context) {
                return Poll::Ready((index, output));
            }
        }
        Poll::Pending
    })
    .await;
    drop(active.swap_remove(index));
    output
}

/// Process independent partitions concurrently with one owner of intake and
/// offset commits.
///
/// The limit includes the pending inbox and all started handlers, even during
/// a rebalance. Within a partition, each delivery is handled and acknowledged
/// before the next one starts. Kafka may return nonconsecutive offsets. The
/// dispatcher uses delivery order within the assignment without inferring gaps
/// from the numeric offsets.
///
/// The receive future must be cancellation-safe. Assignment changes must
/// revoke the whole prior assignment so dropped deliveries can be fetched
/// again. Active handlers from a revoked assignment drain without advancing
/// offsets. Shutdown and errors stop new work and drain every active future.
/// Dropping the dispatcher itself leaves unsettled deliveries replayable.
///
/// # Errors
///
/// Returns the first intake, handler, acknowledgement or shutdown error after
/// draining active handlers. After an error it leaves further offsets pending.
pub async fn dispatch_commands<D: PartitionDelivery, E>(
    limit: NonZeroUsize,
    mut receive: impl AsyncFnMut() -> Result<D, E>,
    current_epoch: impl Fn() -> u64,
    handle: impl AsyncFn(&D) -> Result<(), E>,
    mut acknowledge: impl FnMut(D) -> Result<(), E>,
    shutdown: impl Future<Output = Result<(), E>>,
) -> Result<(), E> {
    let mut epoch = current_epoch();
    let mut pending = VecDeque::<D>::new();
    let mut active = Vec::new();
    let mut stopping = None;
    tokio::pin!(shutdown);

    loop {
        if active.is_empty() &&
            let Some(result) = stopping.take()
        {
            return result;
        }

        let next_epoch = current_epoch();
        if epoch != next_epoch {
            epoch = next_epoch;
            pending.retain(|delivery| delivery.assignment_epoch() == epoch);
        }

        let ready_index = pending.iter().position(|delivery| {
            active.iter().all(|entry: &InFlight<_>| {
                entry.partition != delivery.partition()
            })
        });
        tokio::select! {
            biased;

            result = &mut shutdown, if stopping.is_none() => {
                stopping = Some(result);
                pending.clear();
            }
            settled = completed(&mut active), if !active.is_empty() => {
                let (delivery, result): (D, Result<(), E>) = settled;
                let outcome = result.and_then(|()| {
                    if stopping.as_ref().is_none_or(Result::is_ok) &&
                        delivery.assignment_epoch() == current_epoch() {
                        return acknowledge(delivery);
                    }
                    Ok(())
                });
                if let Err(error) = outcome &&
                    stopping.as_ref().is_none_or(Result::is_ok) {
                    stopping = Some(Err(error));
                    pending.clear();
                }
            }
            Some(index) = ready(ready_index) => {
                if let Some(delivery) = pending.remove(index) {
                    let partition = delivery.partition();
                    let handle = &handle;
                    let future = Box::pin(async move {
                        let outcome = handle(&delivery).await;
                        (delivery, outcome)
                    });
                    active.push(InFlight { partition, future });
                }
            }
            received = receive(), if stopping.is_none() &&
                pending.len() + active.len() < limit.get() => {
                match received {
                    Ok(delivery) if delivery.assignment_epoch() == current_epoch() => {
                        pending.push_back(delivery);
                    }
                    Ok(_) => {}
                    Err(error) => {
                        stopping = Some(Err(error));
                        pending.clear();
                    }
                }
            }
        }
    }
}
