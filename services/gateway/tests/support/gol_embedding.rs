use anyhow::Context;
use serde_json::json;

use super::*;

fn profile() -> Result<EmbeddingProfile> {
    Ok(serde_json::from_str(include_str!(
        "../../../../platform/pipeline/tests/fixtures/embedding_profile.json"
    ))?)
}

#[test]
fn worker_cannot_substitute_a_space_or_overwrite_a_write_receipt() -> Result<()>
{
    let profile = profile()?;
    let mut receipts = [None];
    for selector in [None, Some(profile.index().execution_id())] {
        assert!(release_profile(&profile, selector, &mut receipts).is_err());
        assert_eq!(receipts, [None]);
    }
    let selector = Some(profile.space_id());
    release_profile(&profile, selector, &mut receipts)?;
    let [payload] = &receipts;
    let returned: EmbeddingProfile =
        serde_json::from_str(payload.as_deref().context("missing receipt")?)?;
    assert_eq!(returned, profile);
    let mut signed = [Some("signed".to_owned())];
    assert!(release_profile(&profile, selector, &mut signed).is_err());
    assert_eq!(signed, [Some("signed".to_owned())]);
    Ok(())
}

#[test]
fn transfer_and_write_require_the_published_inference_lineage() -> Result<()> {
    let profile = profile()?;
    let published: Publication = serde_json::from_value(json!({
        "pipeline":[
            {"step":"encode","type":"inference","ontology_required":true,
                "model":"galadril_scribe.retrieval_models.ProfiledEmbeddings",
                "capability_id":"core.model.entity_embedding",
                "params":{"embedding_space_id":profile.space_id(),
                          "gol_transfer_symbol_key":"sample::Text"}},
            {"step":"resolve","type":"resolve","input_from":["encode"]},
            {"step":"rewriter","type":"algorithm","input_from":["encode"]},
            {"step":"changed","type":"sink","input_from":["rewriter"]},
            {"step":"untrusted","type":"inference","ontology_required":true,
                "model":"plugin.DeclaredModel",
                "params":{"embedding_space_id":profile.space_id(),
                          "gol_transfer_symbol_key":"sample::Text"}},
            {"step":"store","type":"sink","input_from":["resolve"]},
            {"step":"other","type":"sink","input_from":["unrelated"]},
            {"step":"cycle","type":"sink","input_from":["cycle"]},
            {"step":"mixed","type":"sink","input_from":["resolve","encode"]}
        ]
    }))?;
    let approved = std::slice::from_ref(&profile);
    for (block, transfer) in
        [("encode", Some("sample::Text")), ("store", None)]
    {
        assert_eq!(published.resolve(block, transfer, approved)?, &profile);
        assert!(published.resolve(block, transfer, &[]).is_err());
    }
    for (block, transfer) in [
        ("other", None),
        ("untrusted", Some("sample::Text")),
        ("changed", None),
        ("cycle", None),
        ("mixed", None),
        ("encode", None),
        ("store", Some("sample::Text")),
        ("missing", Some("sample::Text")),
        ("encode", Some("sample::Wrong")),
    ] {
        assert!(published.resolve(block, transfer, approved).is_err());
    }
    Ok(())
}

#[test]
fn write_requires_the_exact_index_execution_in_the_admitted_tenant()
-> Result<()> {
    let profile = profile()?;
    let mut vector = vec![0.0; profile.dimension()];
    *vector.first_mut().context("missing dimension")? = 1.0;
    let proposal = json!({
        "tenant_id":"tenant_a","embedding_profile":profile.space_id(),
        "modality":"text",
        "embedding_execution_id":profile.index().execution_id(),
        "embedding_artifact_sha256":profile.index().artifact_sha256(),
        "model_name":profile.index().model(),
        "model_version":profile.index().revision(),
        "embedding":vector,
    });
    check_write(&proposal, "tenant_a", &profile)?;
    assert!(check_write(&proposal, "tenant_b", &profile).is_err());
    for (field, forged) in [
        ("embedding_profile", json!("f".repeat(64))),
        (
            "embedding_execution_id",
            json!(profile.query().execution_id()),
        ),
        (
            "embedding_artifact_sha256",
            json!(profile.query().artifact_sha256()),
        ),
        ("model_name", json!("other")),
        ("modality", json!("audio")),
        ("model_version", json!("changed")),
        ("embedding", json!([1.0])),
        ("embedding", json!(vec![0.0; profile.dimension()])),
    ] {
        let mut modified = proposal.clone();
        *modified.get_mut(field).context("missing field")? = forged;
        assert!(check_write(&modified, "tenant_a", &profile).is_err());
    }
    Ok(())
}

#[test]
fn logical_encoder_slot_cannot_authorize_foreign_or_mixed_lineage()
-> Result<()> {
    for (capability, model, admitted) in [
        ("embedding", None, true),
        ("generation", None, false),
        ("embedding", Some("plugin.model"), false),
    ] {
        let publication: Publication = serde_json::from_value(
            json!({"pipeline":[
                {"step":"encode","type":"inference","ontology_required":true,
                 "model_requirement":{"slot":"watch","capability":capability},
                 "model":model,"params":{"gol_transfer_symbol_key":"sample::Text"}},
                {"step":"write","type":"sink","input_from":["encode"]}
            ]}),
        )?;
        for (id, target) in [("encode", Some("sample::Text")), ("write", None)]
        {
            let selected = publication.selection(id, target);
            if admitted {
                assert!(matches!(selected?, Selection::Slot("watch")));
            } else {
                assert!(selected.is_err());
            }
        }
        assert!(publication.selection("encode", Some("foreign")).is_err());
    }
    Ok(())
}
