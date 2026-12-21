//! Compile real generated declarations against the repository host profile.

use std::fs;

use anyhow::{Result, ensure};
use galadril_ontology::ExternalTypeRegistry;
use galadril_ontology::archive::compile_archive;
use galadril_ontology::semantic::{Environment, analyze_project};
use galadril_ontology::syntax::parse_source;
use galadril_registry::domain::gol::GolAuthorityConfig;
use galadril_registry::domain::ingestion::PublishedIngestion;
use galadril_registry::domain::semantics::{
    PipelineBinding, validate_pipeline,
};

#[test]
fn generated_packages_compile_with_the_host_profile() -> Result<()> {
    let authorities: GolAuthorityConfig = serde_json::from_slice(&fs::read(
        "infrastructure/gol/authorities.json",
    )?)?;
    let types = ExternalTypeRegistry::default();
    for dataset in ["causrca", "rivers"] {
        let path = format!("benchmarks/science/models/{dataset}.gol");
        let text = fs::read_to_string(&path)?;
        let syntax = parse_source(&path, &text)?;
        let project = analyze_project(&[syntax], &Environment::new(&types))?;
        let security = authorities.environment(&project)?;
        let archive = compile_archive(&project, &security)?;
        assert!(!archive.bytes().is_empty());
    }
    Ok(())
}

#[test]
fn every_consumer_is_bound_and_routes_are_scoped() -> Result<()> {
    let tag = "a".repeat(32);
    let key = format!("tenant_a/raw/science/{tag}/samples.csv");
    for (dataset, ontology_id) in
        [("causrca", "science.machine"), ("rivers", "science.river")]
    {
        let path = format!("benchmarks/science/models/{dataset}.json");
        let draft = serde_json::from_slice(&fs::read(path)?)?;
        let bindings =
            ["infer", "resolve", "sink", "discover"].map(|block_id| {
                PipelineBinding {
                    block_id,
                    ontology_id,
                }
            });
        validate_pipeline(&draft, &bindings)?;
        assert!(validate_pipeline(&draft, &[]).is_err());
        let routes =
            PublishedIngestion::from_pipeline("observations", &tag, &draft)?;
        ensure!(routes.len() == 1, "expected exactly one primary route");
        for route in routes {
            assert_eq!(route.contract.ontology_id, ontology_id);
            assert!(route.accepts(&key, "text/csv", 1_048_576));
            assert!(!route.accepts(&key, "text/csv", 1_048_577));
            assert!(!route.accepts(&key, "application/json", 100));
            let other = key.replace("tenant_a", "tenant_b");
            assert!(!route.accepts(&other, "text/csv", 100));
        }
    }
    Ok(())
}
