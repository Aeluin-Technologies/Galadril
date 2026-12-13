//! Shared download cancellation, expiry, retry and saturation checks.

use std::future::{pending, ready};
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use tokio::sync::oneshot;

use super::{
    Artifact, Generation, Key, MAX_TRACKED_RANGE_DOWNLOADS, RangeFlights,
    RemoteError, Window, within,
};
use crate::archive::RangeRequest;

fn artifact() -> Artifact {
    Artifact {
        id: Generation::new(),
        pin: [0; 32],
        bytes: 256,
        etag: "\"fixture\"".into(),
        provenance: None,
    }
}

fn range(offset: u64) -> RangeRequest {
    RangeRequest {
        sha256: [1; 32],
        length: 1,
        offset,
    }
}

struct DropProbe(Arc<AtomicUsize>);

impl Drop for DropProbe {
    fn drop(&mut self) {
        self.0.fetch_add(1, Ordering::Relaxed);
    }
}

#[tokio::test]
async fn either_reader_can_expire_without_handing_its_window_to_the_other()
-> Result<(), Box<dyn std::error::Error>> {
    for expire_first in [true, false] {
        let flights = RangeFlights::default();
        let artifact = artifact();
        let key = Key::new(&artifact, range(0));
        let (send, receive) = oneshot::channel::<Arc<[u8]>>();
        let downloads = AtomicUsize::new(0);
        let first = flights.join(key, &artifact, || {
            downloads.fetch_add(1, Ordering::Relaxed);
            Box::pin(async move {
                receive.await.map_err(|_| RemoteError::Unavailable)
            })
        });
        let second = flights.join(key, &artifact, || {
            downloads.fetch_add(1, Ordering::Relaxed);
            Box::pin(ready(Err(RemoteError::Unavailable)))
        });
        let (expiring, surviving) = if expire_first {
            (first, second)
        } else {
            (second, first)
        };
        let short = Window::new(Duration::from_millis(5));
        let long = Window::new(Duration::from_secs(5));

        assert_eq!(within(short, expiring).await, Err(RemoteError::Expired));
        let payload: Arc<[u8]> = b"fixture".as_slice().into();
        let released = Arc::downgrade(&payload);
        send.send(Arc::clone(&payload))
            .map_err(|_| "range dropped")?;
        let result = within(long, surviving).await?;
        assert!(Arc::ptr_eq(&result, &payload));
        drop(result);
        drop(payload);
        assert!(released.upgrade().is_none());
        assert_eq!(downloads.load(Ordering::Relaxed), 1);
    }
    Ok(())
}

#[tokio::test]
async fn dropping_the_last_range_reader_releases_an_unfinished_download() {
    let flights = RangeFlights::default();
    let artifact = artifact();
    let key = Key::new(&artifact, range(0));
    let released = Arc::new(AtomicUsize::new(0));
    let tracker = DropProbe(Arc::clone(&released));
    let first = flights.join(key, &artifact, || {
        Box::pin(async move {
            let _tracker = tracker;
            pending().await
        })
    });
    let mut first = Box::pin(first);
    assert!(futures::poll!(&mut first).is_pending());
    let second = flights.join(key, &artifact, || {
        Box::pin(ready(Err(RemoteError::Integrity)))
    });
    drop(first);
    assert_eq!(released.load(Ordering::Relaxed), 0);
    drop(second);
    assert_eq!(released.load(Ordering::Relaxed), 1);

    assert_eq!(
        flights
            .join(key, &artifact, || Box::pin(ready(Err(
                RemoteError::Missing
            ))))
            .await,
        Err(RemoteError::Missing)
    );
}

#[tokio::test]
async fn exact_transport_metadata_and_integrity_qualify_shared_ranges()
-> Result<(), RemoteError> {
    let flights = RangeFlights::default();
    let artifact = artifact();
    let request = range(0);
    let key = Key::new(&artifact, request);
    let first = flights.join(key, &artifact, || {
        Box::pin(ready(Ok(b"matched".as_slice().into())))
    });
    let different_etag = Artifact {
        etag: "\"other\"".into(),
        ..artifact.clone()
    };
    let different_length = Artifact {
        bytes: artifact.bytes + 1,
        ..artifact.clone()
    };
    let different_generation = Artifact {
        id: Generation::new(),
        ..artifact.clone()
    };
    let variants = [
        (&different_etag, request),
        (&different_length, request),
        (&different_generation, request),
        (&artifact, range(1)),
        (
            &artifact,
            RangeRequest {
                sha256: [2; 32],
                ..request
            },
        ),
    ];
    for (different, range) in variants {
        let variant =
            flights.join(Key::new(different, range), different, || {
                Box::pin(ready(Err(RemoteError::Integrity)))
            });
        assert_eq!(variant.await, Err(RemoteError::Integrity));
    }
    assert_eq!(first.await?.as_ref(), b"matched");
    Ok(())
}

#[tokio::test]
async fn tracker_saturation_and_recent_failures_fall_back_to_another_read()
-> Result<(), RemoteError> {
    let flights = RangeFlights::default();
    let artifact = artifact();
    let active = (0..MAX_TRACKED_RANGE_DOWNLOADS)
        .map(|offset| {
            flights.join(
                Key::new(&artifact, range(offset as u64)),
                &artifact,
                || Box::pin(pending()),
            )
        })
        .collect::<Vec<_>>();
    let overflow =
        Key::new(&artifact, range(MAX_TRACKED_RANGE_DOWNLOADS as u64));
    let first = flights.join(overflow, &artifact, || Box::pin(pending()));
    assert_eq!(
        flights
            .join(overflow, &artifact, || Box::pin(ready(Err(
                RemoteError::Capacity
            ))))
            .await,
        Err(RemoteError::Capacity)
    );
    drop(first);
    drop(active);

    let failed = flights.join(overflow, &artifact, || {
        Box::pin(ready(Err(RemoteError::Unavailable)))
    });
    let follower = flights.join(overflow, &artifact, || {
        Box::pin(ready(Err(RemoteError::Capacity)))
    });
    assert_eq!(failed.await, Err(RemoteError::Unavailable));
    let retried = flights.join(overflow, &artifact, || {
        Box::pin(ready(Ok(b"retry".as_slice().into())))
    });
    assert_eq!(retried.await?.as_ref(), b"retry");
    assert_eq!(follower.await, Err(RemoteError::Unavailable));
    Ok(())
}
