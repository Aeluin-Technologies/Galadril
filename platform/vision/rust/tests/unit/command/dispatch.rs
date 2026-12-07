//! Tests dispatch and acknowledgement ordering across Kafka partitions.

use std::cell::{Cell, RefCell};
use std::error::Error;
use std::num::NonZeroUsize;
use std::time::Duration;

use tokio::sync::{Notify, mpsc};
use tokio::time::timeout;

use super::{PartitionDelivery, dispatch_commands};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Delivery {
    partition: i32,
    epoch: u64,
    id: u8,
}

impl PartitionDelivery for Delivery {
    fn partition(&self) -> i32 {
        self.partition
    }

    fn assignment_epoch(&self) -> u64 {
        self.epoch
    }
}

fn delivery(partition: i32, epoch: u64, id: u8) -> Delivery {
    Delivery {
        partition,
        epoch,
        id,
    }
}

#[tokio::test]
async fn keeps_partition_order_with_a_bounded_shared_inbox()
-> Result<(), Box<dyn Error>> {
    timeout(Duration::from_secs(3), async {
        let (source, mut broker) = mpsc::channel(4);
        for item in [
            delivery(0, 1, 1),
            delivery(0, 1, 2),
            delivery(1, 1, 3),
            delivery(2, 1, 4),
        ] {
            source.send(item).await?;
        }

        let started = Notify::new();
        let other_partition = Notify::new();
        let third_partition = Notify::new();
        let release_first = Notify::new();
        let release_other = Notify::new();
        let complete = Notify::new();
        let stopped = Cell::new(false);
        let received = Cell::new(0);
        let acknowledged = RefCell::new(Vec::new());
        let bound = NonZeroUsize::try_from(3)?;

        let runner = async {
            let result = dispatch_commands(
                bound,
                async || {
                    let item = broker.recv().await.ok_or("closed")?;
                    received.set(received.get() + 1);
                    Ok(item)
                },
                || 1,
                async |item: &Delivery| match item.id {
                    1 => {
                        started.notify_one();
                        release_first.notified().await;
                        Ok(())
                    },
                    2 => Err(
                        "queued same-partition work started before shutdown",
                    ),
                    3 => {
                        other_partition.notify_one();
                        release_other.notified().await;
                        Ok(())
                    },
                    4 => {
                        third_partition.notify_one();
                        Ok(())
                    },
                    _ => Err("unexpected delivery"),
                },
                |item| {
                    acknowledged.borrow_mut().push(item.id);
                    Ok(())
                },
                async {
                    complete.notified().await;
                    Ok(())
                },
            )
            .await;
            stopped.set(true);
            result
        };

        let observe = async {
            started.notified().await;
            other_partition.notified().await;
            assert_eq!(received.get(), 3);
            assert!(acknowledged.borrow().is_empty());

            release_other.notify_one();
            third_partition.notified().await;
            assert_eq!(received.get(), 4);
            assert_eq!(*acknowledged.borrow(), [3, 4]);

            complete.notify_one();
            tokio::task::yield_now().await;
            assert!(!stopped.get());
            release_first.notify_one();
        };

        let (result, ()) = tokio::join!(runner, observe);
        assert_eq!(result, Ok(()));
        assert_eq!(*acknowledged.borrow(), [3, 4, 1]);
        Ok::<(), Box<dyn Error>>(())
    })
    .await??;
    Ok(())
}

#[tokio::test]
async fn rebalance_discards_queued_generation_and_drains_inflight_without_commit()
-> Result<(), Box<dyn Error>> {
    timeout(Duration::from_secs(3), async {
        let (source, mut broker) = mpsc::channel(3);
        source.send(delivery(0, 1, 1)).await?;
        source.send(delivery(0, 1, 2)).await?;

        let epoch = Cell::new(1);
        let started = Notify::new();
        let reassigned = Notify::new();
        let release = Notify::new();
        let committed = Notify::new();
        let acknowledged = RefCell::new(Vec::new());
        let bound = NonZeroUsize::try_from(3)?;

        let runner = dispatch_commands(
            bound,
            async || {
                let item = broker.recv().await.ok_or("closed")?;
                if item.epoch == 2 {
                    epoch.set(2);
                    reassigned.notify_one();
                }
                Ok(item)
            },
            || epoch.get(),
            async |item: &Delivery| match item.id {
                1 => {
                    started.notify_one();
                    release.notified().await;
                    Ok(())
                },
                2 => Err("revoked delivery started"),
                3 => Ok(()),
                _ => Err("unexpected delivery"),
            },
            |item| {
                acknowledged.borrow_mut().push(item.id);
                committed.notify_one();
                Ok(())
            },
            async {
                committed.notified().await;
                Ok(())
            },
        );

        let observe = async {
            started.notified().await;
            source.send(delivery(0, 2, 3)).await?;
            reassigned.notified().await;
            assert!(acknowledged.borrow().is_empty());
            release.notify_one();
            Ok::<(), mpsc::error::SendError<Delivery>>(())
        };

        let (result, observation) = tokio::join!(runner, observe);
        observation?;
        assert_eq!(result, Ok(()));
        assert_eq!(*acknowledged.borrow(), [3]);
        Ok::<(), Box<dyn Error>>(())
    })
    .await??;
    Ok(())
}

#[tokio::test]
async fn unresolved_handler_keeps_following_partition_offset_pending()
-> Result<(), Box<dyn Error>> {
    timeout(Duration::from_secs(3), async {
        let (source, mut broker) = mpsc::channel(2);
        source.send(delivery(0, 1, 1)).await?;
        source.send(delivery(0, 1, 2)).await?;
        let handled = RefCell::new(Vec::new());
        let acknowledged = RefCell::new(Vec::new());
        let bound = NonZeroUsize::try_from(2)?;

        let result = dispatch_commands(
            bound,
            async || broker.recv().await.ok_or("closed"),
            || 1,
            async |item: &Delivery| {
                handled.borrow_mut().push(item.id);
                Err("handler outcome unconfirmed")
            },
            |item| {
                acknowledged.borrow_mut().push(item.id);
                Ok(())
            },
            std::future::pending(),
        )
        .await;

        assert_eq!(result, Err("handler outcome unconfirmed"));
        assert_eq!(*handled.borrow(), [1]);
        assert!(acknowledged.borrow().is_empty());
        Ok::<(), Box<dyn Error>>(())
    })
    .await??;
    Ok(())
}

#[tokio::test]
async fn advances_a_healthy_partition_after_acknowledging_its_head()
-> Result<(), Box<dyn Error>> {
    timeout(Duration::from_secs(3), async {
        let (source, mut broker) = mpsc::channel(2);
        source.send(delivery(0, 1, 1)).await?;
        source.send(delivery(0, 1, 2)).await?;
        let queued = Notify::new();
        let complete = Notify::new();
        let acknowledged = RefCell::new(Vec::new());
        let bound = NonZeroUsize::try_from(2)?;

        let result = dispatch_commands(
            bound,
            async || {
                let item = broker.recv().await.ok_or("closed")?;
                if item.id == 2 {
                    queued.notify_one();
                }
                Ok(item)
            },
            || 1,
            async |item: &Delivery| match item.id {
                1 => {
                    queued.notified().await;
                    assert!(acknowledged.borrow().is_empty());
                    Ok(())
                },
                2 => {
                    assert_eq!(*acknowledged.borrow(), [1]);
                    Ok(())
                },
                _ => Err("unexpected delivery"),
            },
            |item| {
                acknowledged.borrow_mut().push(item.id);
                if item.id == 2 {
                    complete.notify_one();
                }
                Ok(())
            },
            async {
                complete.notified().await;
                Ok(())
            },
        )
        .await;

        assert_eq!(result, Ok(()));
        assert_eq!(*acknowledged.borrow(), [1, 2]);
        Ok::<(), Box<dyn Error>>(())
    })
    .await??;
    Ok(())
}
