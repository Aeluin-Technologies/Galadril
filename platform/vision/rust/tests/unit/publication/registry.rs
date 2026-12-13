//! Tests Registry response identity checks and retry classification.

use super::*;

#[test]
fn pinned_response_must_match_pipeline_and_revision()
-> Result<(), PublicationError> {
    let identity =
        PublicationId::new("tenant", "mail", "revision_2026-12-05_1200")?;
    for (pipeline, revision) in [
        ("foreign", identity.revision_id()),
        (identity.pipeline_id(), "other_revision_2026-12-05_1200"),
    ] {
        let message = proto::Pipeline {
            pipeline_id: pipeline.to_owned(),
            head_revision_id: revision.to_owned(),
            ..Default::default()
        };
        assert!(matches!(
            pinned_publication(&identity, &message),
            Err(RegistryError::InvalidResponse)
        ));
    }
    Ok(())
}

#[test]
fn only_transient_rpc_failures_are_reported_pending() {
    assert_eq!(
        RegistryError::from(Status::not_found("private")),
        RegistryError::Pending
    );
    assert_eq!(
        RegistryError::from(Status::deadline_exceeded("private")),
        RegistryError::Pending
    );
    assert_eq!(
        RegistryError::from(Status::permission_denied("private")),
        RegistryError::Rejected
    );
}
