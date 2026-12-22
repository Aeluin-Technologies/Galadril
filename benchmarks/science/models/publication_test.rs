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

// Compile the reviewed authority and generated drafts into the test so
// runtime filesystem changes cannot substitute a different policy or route.
const HOST: &[u8] = include_bytes!(env!("HOST_AUTHORITIES"));
const BASELINE: &[u8] = include_bytes!(env!("AUTHORITY_BASELINE"));

#[test]
fn generated_packages_compile_with_the_host_profile() -> Result<()> {
    let authorities: GolAuthorityConfig = serde_json::from_slice(HOST)?;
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
    let drafts: [(&[u8], &str); 2] = [
        (include_bytes!(env!("CAUSRCA_DRAFT")), "science.machine"),
        (include_bytes!(env!("RIVERS_DRAFT")), "science.river"),
    ];
    for (bytes, ontology_id) in drafts {
        let draft = serde_json::from_slice(bytes)?;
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

    let authority: GolAuthorityConfig = serde_json::from_slice(BASELINE)?;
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

mod worker_schema {
    use std::fs;
    use std::sync::Arc;

    use anyhow::Result;
    use cedar_policy::{Context, Entity, EntityId, EntityUid};
    use galadril_ontology::authorization::{
        Access, Clearance, Consistency, Contract, Evidence, ExecutionContext,
        Flow, Instance, InstanceEvidence, Operation, PermissionCheck,
        PermissionOutcome, PermissionProvider, Principal, Route,
        TrustedRuntime,
    };
    use galadril_ontology::export::{
        ExportError, ExportOptions, ExportRequest, IntegerEncoding,
        ProjectExporter, Projection, SchemaPart, Selection,
    };
    use galadril_ontology::semantic::{Environment, analyze_project};
    use galadril_ontology::syntax::parse_source;
    use galadril_ontology::{
        Classification, ExternalTypeRegistry, ModuleVersion, Version,
    };
    use galadril_registry::domain::gol::{
        GolAuthorityConfig, registered_json_mappings,
    };
    use serde_json::json;

    /// A single test reader can describe only this tenant's Measurement
    /// schema. The compiled Cedar, relationship and IFC obligations still
    /// run.
    struct Reader<'a> {
        contract: &'a Contract,
        access: &'a Access,
        state: Arc<ExecutionContext>,
    }

    fn principal() -> Result<Principal> {
        Ok(Principal {
            issuer: "fixture".into(),
            tenant: "tenant_a".into(),
            subject_type: "user".into(),
            subject_id: "reader".into(),
            cedar: EntityUid::from_type_name_and_id(
                "Gol::Principal".parse()?,
                EntityId::new("tenant_a/reader"),
            ),
        })
    }

    impl TrustedRuntime for Reader<'_> {
        fn computation(
            &self,
            actor: &Principal,
        ) -> Option<Arc<ExecutionContext>> {
            (actor.tenant == self.access.instance.tenant &&
                actor.subject_id.as_ref() == "reader")
                .then(|| Arc::clone(&self.state))
        }

        fn verify(&self, access: &Access) -> Option<Evidence> {
            if access.instance != self.access.instance ||
                access.destination != self.access.destination ||
                access.purpose != self.access.purpose ||
                access.route.operation != Operation::Describe
            {
                return None;
            }
            let descriptor = self.contract.descriptor(&access.route)?;
            let resource = EntityUid::from_type_name_and_id(
                descriptor.cedar_resource_type().clone(),
                EntityId::new(access.instance.object_id()?),
            );
            let actor = principal().ok()?;
            let entities = [actor.cedar.clone(), resource]
                .into_iter()
                .map(|uid| {
                    Entity::new(uid, Default::default(), Default::default())
                        .ok()
                })
                .collect::<Option<Vec<_>>>()?;
            Some(Evidence {
                principal: actor,
                max_clearance: Clearance::new(Classification::Restricted),
                primary: InstanceEvidence {
                    instance: access.instance.clone(),
                    revision: "fixture-schema".into(),
                    flow: None,
                },
                dependencies: Default::default(),
                versions: self.contract.versions().clone(),
                consistency: Consistency::FullyConsistent,
                context: Context::from_json_value(
                    json!({"hour_utc": 12, "mfa": true}),
                    None,
                )
                .ok()?,
                context_flow: Flow::new(Classification::Public),
                entities,
                relationship_context: Default::default(),
                destination: access.destination.clone(),
                purpose: access.purpose.clone(),
            })
        }
    }

    impl PermissionProvider for Reader<'_> {
        async fn check(
            &self,
            request: PermissionCheck<'_>,
        ) -> PermissionOutcome {
            if request.permission.as_str() == "describe" &&
                request.resource_type == "gol_resource" &&
                self.access.instance.object_id().as_deref() ==
                    Some(request.resource_id) &&
                self.computation(request.principal).is_some()
            {
                PermissionOutcome::Allow(Consistency::FullyConsistent)
            } else {
                PermissionOutcome::Deny
            }
        }
    }

    #[tokio::test]
    async fn measurement_requires_canonical_decimal_u64() -> Result<()> {
        let authority: GolAuthorityConfig =
            serde_json::from_slice(super::BASELINE)?;
        let types = ExternalTypeRegistry::default();
        let mappings = registered_json_mappings()?;
        let options = ExportOptions {
            integers: IntegerEncoding::DecimalStrings,
            allow_float_rounding: true,
            ..ExportOptions::default()
        };
        for (dataset, name) in
            [("causrca", "science.machine"), ("rivers", "science.river")]
        {
            let path = format!("benchmarks/science/models/{dataset}.gol");
            let text = fs::read_to_string(&path)?;
            let syntax = parse_source(&path, &text)?;
            let project =
                analyze_project(&[syntax], &Environment::new(&types))?;
            let security = authority.environment(&project)?;
            let exporter = ProjectExporter::new(&project, &security)?;
            let module =
                ModuleVersion::new(name.parse()?, Version::new(1, 0, 0));
            let owner = module.reference("Measurement".parse()?);
            let access = Access {
                route: Route::new(owner.clone(), Operation::Describe),
                instance: Instance {
                    tenant: "tenant_a".into(),
                    owner,
                    id: "__schema".into(),
                },
                destination: "browser".parse()?,
                purpose: "ontology_exploration".parse()?,
            };
            let projection = Projection::new(Selection::new(
                access,
                [
                    "kind".parse()?,
                    "sample_index".parse()?,
                    "coordinate".parse()?,
                ],
            )?);
            let reader = Reader {
                contract: exporter.contract(),
                access: &projection.root.access,
                state: Arc::new(ExecutionContext::from_inputs(
                    &principal()?,
                    Clearance::new(Classification::Restricted),
                    Flow::new(Classification::Restricted),
                )?),
            };
            let schema = exporter
                .export_schema(
                    &ExportRequest {
                        projection: &projection,
                        part: SchemaPart::Value,
                        options: &options,
                        mappings: &mappings,
                    },
                    &reader,
                    &reader,
                )
                .await?;
            let measurement = |index: serde_json::Value| {
                json!({
                    "kind": "measurement",
                    "sample_index": index,
                    "coordinate": "0.001",
                })
            };
            for index in [0_u64, 42, u64::MAX] {
                schema
                    .validate_json(&measurement(json!(index.to_string())))?;
                assert_eq!(
                    schema.validate_json(&measurement(json!(index))),
                    Err(ExportError::InvalidJson)
                );
            }
            for invalid in
                ["", "-1", "01", "+1", "1.0", "1e2", "18446744073709551616"]
            {
                assert_eq!(
                    schema.validate_json(&measurement(json!(invalid))),
                    Err(ExportError::InvalidJson)
                );
            }
        }
        Ok(())
    }
}

#[test]
fn scientific_storage_retains_ingress_across_all_compiled_routes() -> Result<()>
{
    use galadril_ontology::Classification;
    use galadril_ontology::authorization::{Compilation, Flow, compile};

    let mut authority: GolAuthorityConfig = serde_json::from_slice(BASELINE)?;
    let ingress = Flow::new(Classification::Restricted);
    for module in ["science.machine", "science.river"] {
        assert!(
            authority
                .module_floors
                .insert(module.parse()?, ingress.clone())
                .is_none()
        );
    }
    for (name, purpose) in [
        ("browser", "ontology_exploration"),
        ("kafka", "pipeline_dispatch"),
        ("identity_compute", "identity_resolution"),
        ("identity_state", "identity_resolution"),
        ("eskg", "persistence"),
        ("causal_state", "causal_analysis"),
        ("eskg", "causal_analysis"),
    ] {
        let destination: galadril_ontology::QualifiedName = name.parse()?;
        let sink = authority
            .sinks
            .get(&destination)
            .ok_or_else(|| anyhow::anyhow!("Missing sink {name}"))?;
        assert_eq!(sink.clearance, Classification::Restricted);
        assert!(ingress.compartments.is_subset(&sink.compartments));
        assert!(
            sink.purposes.contains(
                &purpose.parse::<galadril_ontology::QualifiedName>()?
            )
        );
    }
    let types = ExternalTypeRegistry::default();
    for dataset in ["causrca", "rivers"] {
        let path = format!("benchmarks/science/models/{dataset}.gol");
        let text = fs::read_to_string(&path)?;
        let syntax = parse_source(&path, &text)?;
        let project = analyze_project(&[syntax], &Environment::new(&types))?;
        let security = authority.environment(&project)?;
        let Compilation::Validated(contract) = compile(&project, &security)
        else {
            anyhow::bail!("Cannot verify the protected scientific authority");
        };
        assert!(contract.flows().len() > 0);
        for (_, flow) in contract.flows() {
            assert_eq!(flow, &ingress);
        }
        for (_, route) in contract.routes() {
            assert_eq!(route.flow(), &ingress);
            assert_eq!(
                route.control_flow(),
                &Flow::new(Classification::Public)
            );
            assert!(route.fields().is_empty());
        }
    }
    Ok(())
}
