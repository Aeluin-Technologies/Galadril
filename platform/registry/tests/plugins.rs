//! Shipped plugin sources use the production GOL compiler and approved
//! profile.

use anyhow::{Context, Result, ensure};
use galadril_ontology::archive::compile_archive;
use galadril_ontology::authorization::compile;
use galadril_ontology::semantic::Environment;
use galadril_registry::gol::{
    GolAuthorityConfig, GolFile, analyze_files, registered_external_types,
};
use sha2::{Digest, Sha256};

const APPROVAL: &str =
    include_str!("../../../infrastructure/gol/authorities.json");
const SCHEMA: &str = include_str!("../../../schemas/spicedb/schema.zed");

const SOURCES: &[(&str, &str)] = &[
    ("law.core", include_str!(env!("CONTRACT_CORE_GOL"))),
    ("law.filings", include_str!(env!("CONTRACT_FILINGS_GOL"))),
    (
        "law.arguments",
        include_str!(env!("CONTRACT_ARGUMENTS_GOL")),
    ),
    ("law.evidence", include_str!(env!("CONTRACT_EVIDENCE_GOL"))),
    (
        "law.litigation",
        include_str!(env!("CONTRACT_LITIGATION_GOL")),
    ),
    (
        "law.administratif",
        include_str!(env!("CONTRACT_ADMINISTRATIF_GOL")),
    ),
    (
        "law.judiciaire",
        include_str!(env!("CONTRACT_JUDICIAIRE_GOL")),
    ),
    ("law.penal", include_str!(env!("CONTRACT_PENAL_GOL"))),
    (
        "communication.mail",
        include_str!(env!("CONTRACT_MAIL_GOL")),
    ),
    (
        "communication.delivery",
        include_str!(env!("CONTRACT_DELIVERY_GOL")),
    ),
    (
        "law.correspondence",
        include_str!(env!("CONTRACT_CORRESPONDENCE_GOL")),
    ),
];

fn registry_with_deployment_approval()
-> Result<galadril_registry::domain::Registry<memory::MemoryStore>> {
    let client = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .behavior_version_latest()
            .region(aws_sdk_s3::config::Region::new("us-east-1"))
            .build(),
    );
    registry_with_artifact_client(client)
}

fn registry_with_artifact_client(
    client: aws_sdk_s3::Client,
) -> Result<galadril_registry::domain::Registry<memory::MemoryStore>> {
    use std::sync::Arc;

    use galadril_registry::domain::Registry;
    use galadril_registry::gol_service::{
        GolPublicationConfig, MetadataProvisioner,
    };

    struct UnusedMetadata;
    #[async_trait::async_trait]
    impl MetadataProvisioner for UnusedMetadata {
        async fn provision(
            &self,
            _tenant: &str,
            _ontology: &str,
            _actor: &str,
            _candidates: &[galadril_ontology::SymbolRef],
        ) -> Result<()> {
            anyhow::bail!("unexpected metadata provisioning")
        }
    }
    let config = GolPublicationConfig::new(
        client,
        "ontology-artifacts",
        serde_json::from_str(APPROVAL)?,
        registered_external_types()?,
        Arc::new(UnusedMetadata),
    )?;
    Ok(Registry::new(memory::MemoryStore::default()).with_gol(config))
}

async fn versioning_request(
    listener: &tokio::net::TcpListener,
) -> Result<tokio::net::TcpStream> {
    use tokio::io::{AsyncBufReadExt as _, BufReader};

    let (mut connection, _) = listener.accept().await?;
    let mut line = String::new();
    BufReader::new(&mut connection).read_line(&mut line).await?;
    ensure!(
        line.starts_with("GET ") && line.contains("?versioning"),
        "expected a bucket versioning check"
    );
    Ok(connection)
}

async fn fail_versioning(listener: &tokio::net::TcpListener) -> Result<()> {
    use tokio::io::AsyncWriteExt as _;

    let mut connection = versioning_request(listener).await?;
    let body = "<Error><Code>ServiceUnavailable</Code><Message>try again</Message></Error>";
    let response = format!(
        "HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/xml\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    connection.write_all(response.as_bytes()).await?;
    connection.shutdown().await?;
    Ok(())
}

#[tokio::test]
async fn a_cancelled_store_initializer_releases_its_key_for_retry()
-> Result<()> {
    use std::time::Duration;

    use galadril_registry::gol_service::SaveGolOntology;

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let client = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .behavior_version_latest()
            .region(aws_sdk_s3::config::Region::new("us-east-1"))
            .credentials_provider(aws_sdk_s3::config::Credentials::new(
                "test", "test", None, None, "test",
            ))
            .retry_config(aws_sdk_s3::config::retry::RetryConfig::disabled())
            .force_path_style(true)
            .endpoint_url(endpoint)
            .build(),
    );
    let registry = registry_with_artifact_client(client)?;
    let package = "workspace.fixture";
    for (tenant, package) in [
        ("tenant_a", package),
        ("tenant_b", package),
        ("tenant_a", "workspace.other"),
    ] {
        registry
            .save_gol_ontology(SaveGolOntology {
                tenant_id: tenant,
                ontology_id: package,
                display_name: "Fixture",
                files: vec![GolFile {
                    path: "contract.gol".into(),
                    text: format!(
                        r#"ontology {package} version "1.0.0" {{}}"#
                    ),
                }],
                author: "alice",
                expected_revision: None,
                origin: None,
            })
            .await?;
    }

    tokio::time::timeout(Duration::from_secs(8), async {
        let mut leader = Box::pin(registry.gol_workspace("tenant_a", package, None));
        let leader_connection = tokio::select! {
            result = versioning_request(&listener) => result?,
            _ = &mut leader => anyhow::bail!("initializer completed before its versioning response"),
        };

        for (tenant, package) in [("tenant_b", package), ("tenant_a", "workspace.other")] {
            let (response, read) = tokio::join!(fail_versioning(&listener), registry.gol_workspace(tenant, package, None));
            response?;
            assert!(read.is_err(), "independent initializer ignored its storage error");
        }

        let mut follower = Box::pin(registry.gol_workspace("tenant_a", package, None));
        tokio::select! {
            result = tokio::time::timeout(Duration::from_millis(80), versioning_request(&listener)) => {
                assert!(result.is_err(), "a same-key follower issued a second versioning request");
            }
            _ = &mut follower => anyhow::bail!("follower completed while the initializer waited"),
        }
        drop(leader);
        drop(leader_connection);

        let (response, read) = tokio::join!(fail_versioning(&listener), follower);
        response?;
        assert!(read.is_err(), "restarted initializer ignored its storage error");

        let (response, read) = tokio::join!(fail_versioning(&listener), registry.gol_workspace("tenant_a", package, None));
        response?;
        assert!(read.is_err(), "failed initialization was accepted");
        Ok::<_, anyhow::Error>(())
    }).await??;
    Ok(())
}

#[tokio::test]
async fn a_missing_companion_cannot_be_admitted_as_an_external_dependency()
-> Result<()> {
    use galadril_registry::gol_service::{
        GolCompileApproval, SaveGolOntology,
    };

    let registry = registry_with_deployment_approval()?;
    let workspace = registry
        .save_gol_ontology(SaveGolOntology {
            tenant_id: "tenant_a",
            ontology_id: "communication.mail",
            display_name: "Mail",
            files: vec![GolFile {
                path: "mail.gol".into(),
                text: r#"ontology communication.mail version "1.0.0" {
                    import communication.people version "1.0.0";
                }"#
                .into(),
            }],
            author: "alice",
            expected_revision: None,
            origin: None,
        })
        .await?;
    let revision = &workspace.summary.source_revision;
    let preview = registry
        .preview_gol_dependencies(
            "tenant_a",
            "communication.mail",
            revision,
            &[],
        )
        .await?;

    assert!(preview.required_owners.is_empty());
    assert!(preview.dependencies.is_empty());
    let approval = GolCompileApproval {
        plan_pin: preview.plan_pin.context("missing diagnostic plan pin")?,
        approved_owners: Vec::new(),
    };
    let result = registry
        .validate_gol_ontology(
            "tenant_a",
            "communication.mail",
            revision,
            &approval,
        )
        .await?;
    assert_eq!(result.status, "invalid");
    assert_eq!(result.diagnostics.len(), 1);
    assert_eq!(
        result.diagnostics.first().map(|issue| issue.code.as_str()),
        Some("gol::dependency_identity")
    );
    Ok(())
}

#[tokio::test]
async fn a_package_cannot_shadow_another_modules_approved_owner() -> Result<()>
{
    use galadril_registry::gol_service::SaveGolOntology;

    let registry = registry_with_deployment_approval()?;
    let workspace=registry.save_gol_ontology(SaveGolOntology {tenant_id:"tenant_a",ontology_id:"workspace.shadow",display_name:"Shadow",files:vec![GolFile {path:"shadow.gol".into(),text:"ontology workspace.shadow version \"1.0.0\" {} ontology law.core version \"0.10.0\" {}".into()}],author:"alice",expected_revision:None,origin:None}).await?;
    let preview = registry
        .preview_gol_dependencies(
            "tenant_a",
            "workspace.shadow",
            &workspace.summary.source_revision,
            &[],
        )
        .await?;
    let approval = galadril_registry::gol_service::GolCompileApproval {
        plan_pin: preview.plan_pin.context("missing plan pin")?,
        approved_owners: Vec::new(),
    };
    let result = registry
        .validate_gol_ontology(
            "tenant_a",
            "workspace.shadow",
            &workspace.summary.source_revision,
            &approval,
        )
        .await?;
    ensure!(
        result.status == "invalid" &&
            result.diagnostics.iter().any(
                |diagnostic| diagnostic.code == "gol::module_ownership"
            ),
        "companion module shadowing was admitted"
    );
    let mut source =
        String::from(r#"ontology workspace.consumer version "1.0.0" {"#);
    for index in 0..30 {
        use std::fmt::Write as _;
        write!(
            source,
            r#"import budget.dependency{index} version "1.0.0";"#
        )?;
    }
    source.push_str(
        r#"import communication.mail version "1.0.0";
           import communication.people version "1.0.0"; }"#,
    );
    let consumer = registry
        .save_gol_ontology(SaveGolOntology {
            tenant_id: "tenant_a",
            ontology_id: "workspace.consumer",
            display_name: "Consumer",
            files: vec![GolFile {
                path: "consumer.gol".into(),
                text: source,
            }],
            author: "alice",
            expected_revision: None,
            origin: None,
        })
        .await?;
    let preview = registry
        .preview_gol_dependencies(
            "tenant_a",
            "workspace.consumer",
            &consumer.summary.source_revision,
            &[],
        )
        .await?;
    ensure!(
        preview.required_owners.len() == 31 &&
            preview
                .required_owners
                .iter()
                .any(|owner| owner == "communication.mail") &&
            preview
                .required_owners
                .iter()
                .all(|owner| owner != "communication.people"),
        "two modules of the same owner must consume one approval slot"
    );
    Ok(())
}

#[tokio::test]
async fn registry_validation_applies_the_approved_authoring_floor()
-> Result<()> {
    use galadril_registry::gol_service::{
        GolCompileApproval, SaveGolOntology,
    };

    let registry = registry_with_deployment_approval()?;
    for (tenant, compartment) in [("tenant_a", "Legal"), ("tenant_b", "Audit")]
    {
        let text = format!(
            r#"ontology workspace.authoring version "1.0.0" {{
                security label Example {{ classification: Restricted; compartments: [{compartment}]; }}
                entity Item {{ field title: String; }}
                access Item {{
                    resource: "gol_resource";
                    permission read_access {{ relation: "mailbox_owner"; cedar: "Gol::Action::\"read\""; }}
                    permission write_access {{ relation: "write"; cedar: "Gol::Action::\"write\""; }}
                    permission describe {{ relation: "describe"; cedar: "Gol::Action::\"describe\""; }}
                    permission transfer {{ relation: "mailbox_owner_transfer"; cedar: "Gol::Action::\"transfer\""; }}
                    permission execute {{ relation: "execute"; cedar: "Gol::Action::\"execute\""; }}
                }}
            }}"#
        );
        let saved = registry
            .save_gol_ontology(SaveGolOntology {
                tenant_id: tenant,
                ontology_id: "workspace.authoring",
                display_name: "Authoring",
                files: vec![GolFile {
                    path: "authoring.gol".into(),
                    text,
                }],
                author: "alice",
                expected_revision: None,
                origin: None,
            })
            .await?;
        let revision = &saved.summary.source_revision;
        let approval = GolCompileApproval {
            plan_pin: registry
                .preview_gol_dependencies(
                    tenant,
                    "workspace.authoring",
                    revision,
                    &[],
                )
                .await?
                .plan_pin
                .context("missing plan pin")?,
            approved_owners: Vec::new(),
        };
        let result = registry
            .validate_gol_ontology(
                tenant,
                "workspace.authoring",
                revision,
                &approval,
            )
            .await?;
        if compartment == "Legal" {
            assert_eq!(result.status, "valid", "{:?}", result.diagnostics);
        } else {
            assert_eq!(result.status, "invalid");
            assert!(
                result
                    .diagnostics
                    .iter()
                    .any(|issue| issue.code == "gol::authoring_floor")
            );
        }
    }
    Ok(())
}

#[path = "support/memory.rs"]
mod memory;

#[test]
fn legal_packages_compile_in_publication_order_with_exact_pins() -> Result<()>
{
    let authority: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let types = registered_external_types()?;
    let mut files = Vec::new();
    for &(name, source) in SOURCES {
        files.push(GolFile {
            path: format!("{name}.gol"),
            text: source.into(),
        });
        if !name.starts_with("law.") {
            continue;
        }
        let project = analyze_files(&files, &Environment::new(&types))
            .map_err(|issues| anyhow::anyhow!("{name}: {issues:?}"))?;
        let ontology = name.parse::<galadril_ontology::OntologyId>()?;
        let module = project
            .modules()
            .get(&ontology)
            .context("missing legal module")?;
        let version = if name == "law.correspondence" {
            galadril_ontology::Version::new(1, 4, 0)
        } else {
            galadril_ontology::Version::new(0, 10, 0)
        };
        ensure!(
            module.module().version() == &version,
            "unexpected version for {name}"
        );
        ensure!(
            authority.module_owners.get(&ontology) == Some(&ontology),
            "unexpected owner for {name}"
        );
        compile_archive(&project, &authority.environment(&project)?)?;
    }
    Ok(())
}

#[test]
fn plugin_sources_are_semantically_and_security_valid_under_real_deployment_contracts()
-> Result<()> {
    let types = registered_external_types()?;
    let files = SOURCES
        .iter()
        .map(|(module, text)| GolFile {
            path: format!("{module}.gol"),
            text: (*text).into(),
        })
        .collect::<Vec<_>>();
    let project = analyze_files(&files, &Environment::new(&types)).map_err(
        |errors| {
            anyhow::anyhow!(
                "{}",
                errors
                    .iter()
                    .map(|error| format!(
                        "{}:{}..{} {}",
                        error.path, error.start, error.end, error.message
                    ))
                    .collect::<Vec<_>>()
                    .join("; ")
            )
        },
    )?;
    let authority: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let expected: [u8; 32] = Sha256::digest(SCHEMA.as_bytes()).into();
    ensure!(
        authority.relationship_schema.sha256 == expected,
        "approved SpiceDB snapshot fingerprint differs from deployed schema"
    );
    let environment = authority.environment(&project)?;
    for (module, names) in [
        (
            "communication.mail",
            &[
                "MailboxAccount",
                "MessageOccurrence",
                "Conversation",
                "Correspondent",
                "Attachment",
                "MessageObservation",
                "ConversationMessage",
                "MessageParticipant",
            ][..],
        ),
        (
            "communication.delivery",
            &[
                "MailboxAccount",
                "MessageOccurrence",
                "SynchronizationCheckpoint",
                "ReplyDraft",
                "DeliveryReceipt",
            ][..],
        ),
        (
            "law.core",
            &[
                "Appearance",
                "Participation",
                "LegalOrder",
                "GoverningLaw",
                "AuthorityCitation",
                "AuthorityTreatment",
                "ContestedAct",
                "ProceedingContestedActs",
                "CaseEvidence",
                "CaseExhibits",
                "CaseFilings",
                "EvidenceCandidate",
                "ProceedingLink",
                "ExhibitReference",
            ],
        ),
        (
            "law.administratif",
            &["AdministrativeApplication", "InterimRelief", "PriorReview"],
        ),
        ("law.filings", &["FilingRevision", "Claim"]),
        ("law.arguments", &["Argument"]),
        (
            "law.evidence",
            &["Allegation", "EvidenceAssessment", "JudicialFinding"],
        ),
        (
            "law.litigation",
            &["ProceduralEvent", "Notification", "DeadlineAssessment"],
        ),
    ] {
        let module = module.parse::<galadril_ontology::OntologyId>()?;
        for name in names {
            let name = name.parse::<galadril_ontology::Name>()?;
            ensure!(
                project
                    .symbols()
                    .keys()
                    .any(|symbol| symbol.key().ontology() == &module &&
                        symbol.key().name() == &name),
                "missing declared business contract {module}::{name}"
            );
        }
    }
    for name in [
        "communication.mail.ValidMailboxConnection.condition",
        "communication.mail.ValidOccurrenceUid.condition",
        "communication.delivery.ValidMessageUid.condition",
        "communication.delivery.ValidCheckpoint.condition",
        "law.filings.PositiveFilingRevision.condition",
        "law.core.ValidEvidenceLocator.condition",
        "law.core.PositiveRevision.condition",
    ] {
        ensure!(
            project
                .expressions()
                .keys()
                .any(|key| key.to_string() == name),
            "missing checked invariant {name}"
        );
    }
    let result = compile(&project, &environment);
    let contract = result
        .publishable()
        .ok_or_else(|| anyhow::anyhow!("{:?}", result.issues()))?;
    ensure!(
        contract
            .flows()
            .all(|(_, flow)| authority.authoring_floor.dominates(flow)),
        "source-authoring floor omits a protected plugin flow"
    );
    require_protected_mail_routes(contract)?;
    compile_archive(&project, &environment)?;
    Ok(())
}

#[test]
fn common_law_extension_compiles_without_french_plugins() -> Result<()> {
    let source = r#"
        ontology example.precedent version "1.0.0" {
            import law.core version "0.10.0" as LegalBase;
            security label Record {
                classification: Restricted;
                compartments: [Legal];
            }
            entity Holding {
                field citation: Ref<law.core.AuthorityCitation> @label(Record);
                field decision: Ref<law.core.JudicialDecision> @label(Record);
                field jurisdiction: Ref<law.core.LegalOrder> @label(Record);
                field ratio_decidendi: String @label(Record);
                field obiter_dictum: Option<String> @label(Record);
            }
            access Holding {
                resource: "gol_resource";
                permission read_access { relation: "read"; cedar: "Gol::Action::\"read\""; }
                permission write_access { relation: "write"; cedar: "Gol::Action::\"write\""; }
                permission describe { relation: "describe"; cedar: "Gol::Action::\"describe\""; }
                permission transfer { relation: "transfer"; cedar: "Gol::Action::\"transfer\""; }
                permission execute { relation: "execute"; cedar: "Gol::Action::\"execute\""; }
            }
        }
    "#;
    let files = [
        GolFile {
            path: "precedent.gol".into(),
            text: source.into(),
        },
        GolFile {
            path: "core.gol".into(),
            text: include_str!(env!("CONTRACT_CORE_GOL")).into(),
        },
    ];
    let types = registered_external_types()?;
    let project = analyze_files(&files, &Environment::new(&types))
        .map_err(|_| anyhow::anyhow!("invalid common law extension"))?;
    let authority: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let environment = authority.environment(&project)?;
    let result = compile(&project, &environment);
    ensure!(result.publishable().is_some(), "{:?}", result.issues());
    compile_archive(&project, &environment)?;
    Ok(())
}

#[test]
fn instance_keys_have_explicit_compiled_access_routes() -> Result<()> {
    use galadril_ontology::FieldRef;
    use galadril_ontology::authorization::{Operation, Route};

    let types = registered_external_types()?;
    let files = [GolFile {
        path: "samples.gol".into(),
        text: include_str!(
            "../../../tests/e2e/fixtures/prism/galadril_plugins/prism/samples.gol"
        )
        .into(),
    }];
    let project = analyze_files(&files, &Environment::new(&types))
        .map_err(|_| anyhow::anyhow!("invalid key fixture"))?;
    let authority: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let environment = authority.environment(&project)?;
    let result = compile(&project, &environment);
    let contract = result
        .publishable()
        .ok_or_else(|| anyhow::anyhow!("{:?}", result.issues()))?;
    let lookup = |name: &str| {
        project
            .symbols()
            .keys()
            .find(|member| member.key().name().as_str() == name)
            .cloned()
            .context("missing Prism declaration")
    };
    let entry = lookup("Sample")?;
    let relation = lookup("Pair")?;
    for target in [&entry, &relation] {
        assert!(
            contract
                .descriptor(&Route::new(target.clone(), Operation::Write))
                .is_some()
        );
    }
    let key = FieldRef::new(entry, "code".parse()?);
    assert!(
        contract
            .descriptor(&Route::new(key.clone(), Operation::Write))
            .is_none()
    );
    for operation in [Operation::Read, Operation::Transfer] {
        assert!(
            contract
                .descriptor(&Route::new(key.clone(), operation))
                .is_some()
        );
    }
    compile_archive(&project, &environment)?;
    Ok(())
}

fn require_protected_mail_routes(
    contract: &galadril_ontology::authorization::Contract,
) -> Result<()> {
    use galadril_ontology::Reference;
    use galadril_ontology::authorization::Operation;

    let module =
        "communication.mail".parse::<galadril_ontology::OntologyId>()?;
    let mut roots = std::collections::BTreeSet::new();
    for (route, descriptor) in contract.routes() {
        let owner = match &route.target {
            Reference::Symbol(symbol) => symbol,
            Reference::Field(field) => &field.owner,
            _ => continue,
        };
        let name = owner.key().name().as_str();
        if owner.key().ontology() != &module ||
            !matches!(
                name,
                "MailboxAccount" | "Attachment" | "ConversationMessage"
            )
        {
            continue;
        }
        let requires = |permission: &str| {
            descriptor.bindings().any(|binding| {
                binding.relationship.permission.as_str() == permission
            })
        };
        match route.operation {
            Operation::Read | Operation::Transfer => {
                ensure!(requires("read") && requires("mailbox_owner"));
                if route.operation == Operation::Transfer {
                    ensure!(requires("transfer"));
                    if matches!(route.target, Reference::Symbol(_)) {
                        roots.insert(name);
                    }
                }
            },
            Operation::Describe | Operation::DescribeTransfer => {
                ensure!(requires("describe") && !requires("mailbox_owner"));
            },
            _ => {},
        }
    }
    ensure!(roots.len() == 3, "Missing transfer routes");
    Ok(())
}

#[test]
fn prism_can_require_an_independent_read_guard() -> Result<()> {
    use galadril_ontology::FieldRef;
    use galadril_ontology::authorization::{Operation, Route};

    let source = include_str!(
        "../../../tests/e2e/fixtures/prism/galadril_plugins/prism/samples.gol"
    );
    let files = [GolFile {
        path: "samples.gol".into(),
        text: source.replacen(
            "permission read_access {",
            r#"permission read_access_guard { relation: "execute"; cedar: "Gol::Action::\"execute\""; }
            permission read_access {"#,
            1,
        ),
    }];
    let types = registered_external_types()?;
    let project = analyze_files(&files, &Environment::new(&types))
        .map_err(|_| anyhow::anyhow!("invalid guarded Prism fixture"))?;
    let authority: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let environment = authority.environment(&project)?;
    let result = compile(&project, &environment);
    let contract = result
        .publishable()
        .ok_or_else(|| anyhow::anyhow!("{:?}", result.issues()))?;
    let sample = project
        .symbols()
        .keys()
        .find(|member| member.key().name().as_str() == "Sample")
        .context("missing Prism sample")?;
    let key = FieldRef::new(sample.clone(), "code".parse()?);
    for operation in [Operation::Read, Operation::Transfer] {
        let route = Route::new(key.clone(), operation);
        let descriptor =
            contract.descriptor(&route).context("missing guarded key")?;
        for required in ["read", "execute"] {
            ensure!(descriptor.bindings().any(|binding| {
                binding.relationship.permission.as_str() == required
            }));
        }
    }
    Ok(())
}

#[test]
fn deployment_copy_contracts_are_checked_before_archive_publication()
-> Result<()> {
    use galadril_ontology::FieldRef;
    let types = registered_external_types()?;
    let files = [GolFile {
        path: "samples.gol".into(),
        text: include_str!("../../../tests/e2e/fixtures/prism/galadril_plugins/prism/samples.gol").into(),
    }];
    let project = analyze_files(&files, &Environment::new(&types))
        .map_err(|_| anyhow::anyhow!("invalid sample"))?;
    let sample = project
        .symbols()
        .keys()
        .find(|r| r.key().name().as_str() == "Sample")
        .context("missing sample")?;
    let field = FieldRef::new(sample.clone(), "title".parse()?);
    let original: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let legacy = original.revision.clone();
    let current = original.environment(&project)?.revision;
    assert_ne!(current, legacy);
    let mut previous = current.clone();
    for (encoding, expected) in [("utf8", true), ("boolean", false)] {
        let mut approval: serde_json::Value = serde_json::from_str(APPROVAL)?;
        approval
            .as_object_mut()
            .context("missing authority")?
            .insert(
                "copies".into(),
                serde_json::json!([{
                    "input": field, "output": field, "encoding": encoding,
                    "destination": "eskg", "purpose": "persistence"
                }]),
            );
        let authority: GolAuthorityConfig = serde_json::from_value(approval)?;
        let env = authority.environment(&project)?;
        assert_ne!(env.revision, current);
        assert_ne!(env.revision, previous);
        previous = env.revision.clone();
        let reloaded: GolAuthorityConfig =
            serde_json::from_slice(&serde_json::to_vec(&authority)?)?;
        assert_eq!(env.revision, reloaded.environment(&project)?.revision);
        assert_eq!(compile_archive(&project, &env).is_ok(), expected);
    }
    Ok(())
}
