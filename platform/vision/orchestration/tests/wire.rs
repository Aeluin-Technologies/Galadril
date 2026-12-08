//! Control protocol tests for versioning, validation and response correlation.

use std::error::Error;

use vision_orchestration::wire::{Operation, Request, Response};

#[test]
fn start_request_round_trips_with_typed_resources()
-> Result<(), Box<dyn Error>> {
    let encoded = br#"{"version":1,"id":1,"operation":{"type":"start","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22","profile":"encoder/cpu","resources":{"cpu_millis":1000,"memory_bytes":4096,"gpu_millis":0,"vram_bytes":0}}}"#;
    let request = Request::decode(encoded)?;
    assert!(matches!(request.operation(), Operation::Start { .. }));
    assert_eq!(Request::decode(&request.encode()?)?, request);
    Ok(())
}

#[test]
fn rejects_versions_untyped_operations_and_invalid_requests() {
    for invalid in [
        r#"{"version":2,"id":1,"operation":{"type":"status","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22"}}"#,
        r#"{"version":1,"id":0,"operation":{"type":"status","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22"}}"#,
        r#"{"version":1,"id":1,"operation":{"type":"load","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22","model":"invalid model"}}"#,
        r#"{"version":1,"id":1,"operation":{"type":"execute","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22","entrypoint":"infer","input":[]}}"#,
        r#"{"version":1,"id":1,"operation":{"type":"start","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22","profile":"encoder/cpu","resources":{"cpu_millis":0,"memory_bytes":4096,"gpu_millis":0,"vram_bytes":0}}}"#,
        r#"{"version":1,"id":1,"operation":{"type":"start","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22","profile":"encoder/cpu","resources":{"cpu_millis":1000,"memory_bytes":4096,"gpu_millis":0,"vram_bytes":1024}}}"#,
        r#"{"version":1,"id":1,"operation":{"type":"destroy","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22","unsafe_force":true}}"#,
    ] {
        assert!(Request::decode(invalid.as_bytes()).is_err());
    }
}

#[test]
fn response_must_match_request_kind_and_correlation()
-> Result<(), Box<dyn Error>> {
    let request = Request::decode(br#"{"version":1,"id":17,"operation":{"type":"status","worker":"51cd359a-110d-4c79-8b5f-fea7bdaf1b22"}}"#)?;
    let stale = Response::decode(br#"{"version":1,"id":16,"outcome":{"type":"status","state":"absent"}}"#)?;
    let wrong = Response::decode(
        br#"{"version":1,"id":17,"outcome":{"type":"ack"}}"#,
    )?;
    let current = Response::decode(br#"{"version":1,"id":17,"outcome":{"type":"status","state":"ready"}}"#)?;

    assert!(stale.correlate(&request).is_err());
    assert!(wrong.correlate(&request).is_err());
    assert!(current.correlate(&request).is_ok());
    Ok(())
}
