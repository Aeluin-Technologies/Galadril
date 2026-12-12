//! Profile identity, asymmetric encoder binding and malformed execution
//! replies.

use anyhow::Context;
use galadril_registry::domain::embedding::canonical_sha256;
use serde_json::json;

use super::*;

pub(crate) fn fixture_profile(
    dimension: usize,
    revision: &str,
) -> Result<EmbeddingProfile> {
    let encoder =
        |role: &str, digest: &str, modalities: &[&str]| -> Result<Value> {
            let mut value = json!({
                "model":format!("example-{role}"), "revision":revision,
                "artifact_sha256":digest.repeat(64), "modalities":modalities,
                "preprocessing":"standard","tokenizer":"tokens-v1",
                "pooling":"last-token","normalization":"l2",
                "parameters":{}, "instruction":role,
            });
            let id = canonical_sha256(&value)?;
            value
                .as_object_mut()
                .context("Malformed fixture")?
                .insert("execution_id".into(), json!(id));
            Ok(value)
        };
    let mut profile = json!({
        "version":1,"dimension":dimension,"metric":"cosine",
        "query":encoder("query","a",&["text"])?,
        "index":encoder("index","b",&["image","text"])?,
    });
    let id = canonical_sha256(&profile)?;
    profile
        .as_object_mut()
        .context("Malformed fixture")?
        .insert("space_id".into(), json!(id));
    Ok(serde_json::from_value(profile)?)
}

#[test]
fn matching_dimensions_never_substitute_for_the_authorized_role() -> Result<()>
{
    let profile = fixture_profile(2, "r1")?;
    let changed = fixture_profile(2, "r2")?;
    assert_ne!(profile.space_id(), changed.space_id());
    for query in [true, false] {
        let encoder = if query {
            profile.query()
        } else {
            profile.index()
        };
        let response = json!({"profile_id":encoder.execution_id(),"encoder":encoder,"vectors":[[1.,0.]]});
        assert_eq!(
            verify_response(response.clone(), &profile, query, 1)?,
            vec![vec![1., 0.]]
        );
        assert!(
            verify_response(response.clone(), &profile, !query, 1).is_err()
        );
        assert!(
            verify_response(response.clone(), &changed, query, 1).is_err()
        );
        assert!(
            verify_response(response.clone(), &profile, query, 2).is_err()
        );
        let wrong_id = json!({"profile_id":profile.space_id(),"encoder":encoder,"vectors":[[1.,0.]]});
        assert!(verify_response(wrong_id, &profile, query, 1).is_err());
        let mut invalid = response;
        invalid
            .as_object_mut()
            .context("Invalid test response")?
            .remove("encoder");
        assert!(verify_response(invalid, &profile, query, 1).is_err());
        for vectors in [
            json!([[1.]]),
            json!([[1., 1.]]),
            json!([[0., 0.]]),
            json!([]),
        ] {
            let invalid = json!({"profile_id":encoder.execution_id(),"encoder":encoder,"vectors":vectors});
            assert!(verify_response(invalid, &profile, query, 1).is_err());
        }
    }
    Ok(())
}
