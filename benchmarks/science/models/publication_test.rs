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

#[test]
fn cold_identity_flow_separates_ingress_from_clearance_and_controls()
-> Result<()> {
    use galadril_ontology::authorization::{
        Clearance, Compilation, Computation, Flow, FlowError, Operation,
        Route, compile,
    };
    use galadril_ontology::{Classification, ModuleVersion, Version};

    let authority: GolAuthorityConfig = serde_json::from_slice(&fs::read(
        "tests/e2e/fixtures/gol-authorities.json",
    )?)?;
    let types = ExternalTypeRegistry::default();
    let mut ceiling = Clearance::new(Classification::Restricted);
    ceiling.compartments.insert("Legal".parse()?);
    ceiling.compartments.insert("Mailbox".parse()?);
    let public = Flow::new(Classification::Public);
    let restricted = Flow::new(Classification::Restricted);
    let destination = "identity_state".parse()?;
    let purpose = "identity_resolution".parse()?;

    for (dataset, name) in
        [("causrca", "science.machine"), ("rivers", "science.river")]
    {
        let path = format!("benchmarks/science/models/{dataset}.gol");
        let text = fs::read_to_string(&path)?;
        let syntax = parse_source(&path, &text)?;
        let project = analyze_project(&[syntax], &Environment::new(&types))?;
        let security = authority.environment(&project)?;
        let Compilation::Validated(contract) = compile(&project, &security)
        else {
            anyhow::bail!("Cannot verify the original scientific authority");
        };
        let module = ModuleVersion::new(name.parse()?, Version::new(1, 0, 0));
        let target = module.reference("IdentityPrototype".parse()?);
        let write = contract
            .descriptor(&Route::new(target, Operation::Write))
            .ok_or_else(|| anyhow::anyhow!("Missing identity write"))?;
        assert_eq!(write.flow(), &public);
        assert!(write.dependencies().is_empty());
        for (_, route) in contract.routes() {
            assert_eq!(route.control_flow(), &public);
            assert!(route.fields().is_empty());
        }
        let mut state =
            Computation::from_inputs(ceiling.clone(), public.clone())?;
        state.observe(write.control_flow())?;
        assert_eq!(state.current_label()?, &public);
        state.check_write(write.flow(), &destination, &purpose)?;
        state.observe(&restricted)?;
        assert_eq!(state.current_label()?, &restricted);
        assert_eq!(
            state.check_write(write.flow(), &destination, &purpose),
            Err(FlowError::WriteDown)
        );
        state.check_write(&restricted, &destination, &purpose)?;
    }
    Ok(())
}
