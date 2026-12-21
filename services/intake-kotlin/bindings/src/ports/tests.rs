use galadril_ingestion_delivery::Frame;
use serde_json::json;

use super::*;

#[test]
fn inspection_retires_only_confirmed_absence() -> Result<()> {
    let payload = json!({
        "Records": [{
            "eventName": "s3:ObjectCreated:Copy",
            "s3": {"bucket": {"name": "lake"}, "object": {"key": "a/raw/b"}}
        }]
    });
    let event =
        Notification::decode(&serde_json::to_vec(&payload)?)?.take(0)?;
    let missing = Err(anyhow::Error::new(RetiredObject).context("HEAD"));
    assert!(observed(event.clone(), missing)?.is_none());
    assert!(observed(event, Err(anyhow::anyhow!("timeout"))).is_err());
    Ok(())
}

#[test]
fn notification_slots_are_single_use_and_bounded() -> Result<()> {
    let candidate = json!({
        "eventName": "s3:ObjectCreated:Put",
        "s3": {"bucket": {"name": "lake"}, "object": {"key": "a/raw/b"}}
    });
    let payload = |count| {
        serde_json::to_vec(&json!({"Records": vec![candidate.clone(); count]}))
    };
    let body = payload(4097)?;
    assert!(body.len() < 1024 * 1024);
    let mut large = Notification::decode(&body)?;
    assert_eq!(large.len(), 4097);
    for index in 0..large.len() {
        assert_eq!(large.take(index)?.bucket, "lake");
    }
    let mut oversized = body;
    oversized.resize(1024 * 1024 + 1, b' ');
    assert!(Notification::decode(&oversized).is_err());
    let mut notification = Notification::decode(&payload(4096)?)?;
    assert_eq!(notification.take(0)?.key, "a/raw/b");
    assert!(notification.take(0).is_err());
    assert!(notification.take(4096).is_err());
    assert_eq!(notification.take(4095)?.bucket, "lake");
    Ok(())
}

#[test]
fn only_reserved_frames_can_be_signed_and_never_twice() -> Result<()> {
    let signer = DeliveryKey::from_bytes(&[47; 32]);
    let pin = Coordinates {
        tenant: "tenant".into(),
        pipeline: "mail".into(),
        revision: "r1".into(),
        source: "input".into(),
    };
    for count in 1..=65 {
        let frames = (0..count)
            .map(|index| (index.to_string(), vec![0, 0, 0, 1, 0]))
            .collect();
        let mut batch = Batch::new(pin.clone(), "raw".into(), frames);
        assert!(batch.check(PermitPhase::Published).is_err());
        for ordinal in 0..count {
            if ordinal % 32 == 0 {
                assert!(batch.sign(&signer).is_err());
                batch.check(PermitPhase::Publish)?;
                batch.reserve();
            }
            let frame = batch.sign(&signer)?;
            assert_eq!(frame.key, ordinal.to_string());
            let expected = Frame {
                topic: "raw",
                key: frame.key.as_bytes(),
                tenant: "tenant",
                pipeline: "mail",
                revision: "r1",
                payload: &frame.value,
            };
            let tag = Some(frame.mac.as_slice());
            assert!(signer.accepts(expected, [tag]));
            assert!(!signer.accepts(
                Frame {
                    revision: "r2",
                    ..expected
                },
                [tag],
            ));
        }
        assert!(batch.sign(&signer).is_err());
        assert!(batch.check(PermitPhase::Publish).is_err());
        assert!(batch.check(PermitPhase::Rejected).is_err());
        batch.check(PermitPhase::Published)?;
    }
    Ok(())
}
