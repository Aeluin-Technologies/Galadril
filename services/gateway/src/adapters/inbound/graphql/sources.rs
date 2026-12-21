//! Typed source management. Expose logical bindings only, even when the
//! control plane reports a driver or transport failure.

use anyhow::{Context, Result};
use galadril_registry::domain::acquisition::{SourceSpec, SourceState};
use juniper::{FieldError, FieldResult, GraphQLInputObject, GraphQLObject};

use super::context::AppContext;
use crate::application::ports::sources::Rejection;
use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::gol::ingestion::Destination;
use crate::application::usecases::sources::{
    Command, Entry, Overview, SourceService,
};
use crate::domain::source_policy::Connection;

#[derive(GraphQLObject)]
pub struct AcquisitionView {
    revision: String,
    catalog: Vec<Connector>,
    items: Vec<AcquisitionSource>,
    destinations: Vec<AcquisitionDestination>,
}

#[derive(GraphQLObject)]
struct Connector {
    id: String,
    title: String,
    description: String,
    version: String,
    installed: bool,
    authorized: bool,
    jvm: bool,
    native: bool,
    qualified: bool,
    connections: Vec<AcquisitionConnection>,
    parameters: Vec<AcquisitionParameter>,
}

#[derive(GraphQLObject)]
struct AcquisitionParameter {
    name: String,
    kind: String,
    required: bool,
}

#[derive(GraphQLObject)]
struct AcquisitionConnection {
    id: String,
    selections: Vec<String>,
    classification: String,
    group: String,
    purpose: String,
    retention_days: i32,
    min_interval_seconds: i32,
}

#[derive(GraphQLObject)]
struct AcquisitionDestination {
    group: String,
    pipeline_id: String,
    revision_id: String,
    source_id: String,
    ontology_id: String,
    symbol_key: String,
    media_types: Vec<String>,
}

#[derive(GraphQLObject)]
struct AcquisitionSource {
    id: String,
    version: String,
    state: String,
    status: String,
    spec: Option<AcquisitionSpec>,
}

impl TryFrom<&Connection> for AcquisitionConnection {
    type Error = anyhow::Error;

    fn try_from(connection: &Connection) -> Result<Self> {
        Ok(Self {
            id: connection.id.clone(),
            selections: connection.selections.clone(),
            classification: connection.classification.clone(),
            group: connection.group.clone(),
            purpose: connection.purpose.clone(),
            retention_days: connection.retention_days.try_into()?,
            min_interval_seconds: connection
                .min_interval_seconds
                .try_into()?,
        })
    }
}

impl TryFrom<Entry<'_>> for Connector {
    type Error = anyhow::Error;

    fn try_from(entry: Entry<'_>) -> Result<Self> {
        let c = entry.connector;
        Ok(Self {
            id: c.id.clone(),
            title: c.title.clone(),
            description: c.description.clone(),
            version: c.version.clone(),
            installed: c.installed,
            authorized: c.installed && !entry.connections.is_empty(),
            jvm: c.jvm,
            native: c.native,
            qualified: c.qualified,
            connections: entry
                .connections
                .into_iter()
                .map(AcquisitionConnection::try_from)
                .collect::<Result<_>>()?,
            parameters: c
                .parameters
                .iter()
                .map(|parameter| AcquisitionParameter {
                    name: parameter.name.clone(),
                    kind: parameter.kind.clone(),
                    required: parameter.required,
                })
                .collect(),
        })
    }
}

impl TryFrom<Destination> for AcquisitionDestination {
    type Error = anyhow::Error;

    fn try_from(value: Destination) -> Result<Self> {
        let route = value.route.context("Missing route")?;
        Ok(Self {
            group: value.group.context("Missing group")?,
            pipeline_id: route.pipeline_id,
            revision_id: route.revision_id,
            source_id: route.source_id,
            ontology_id: route.ontology_id,
            symbol_key: route.symbol_key,
            media_types: value
                .contract
                .formats
                .into_iter()
                .map(|format| format.media_type)
                .collect(),
        })
    }
}

impl TryFrom<Overview<'_>> for AcquisitionView {
    type Error = anyhow::Error;

    fn try_from(view: Overview<'_>) -> Result<Self> {
        let mut items = Vec::with_capacity(view.items.len());
        for source in view.items {
            let state = match source.state {
                SourceState::Draft => "draft",
                SourceState::Validated => "validated",
                SourceState::Active => "active",
                SourceState::Suspended => "suspended",
                SourceState::Revoked => "revoked",
                SourceState::Deleted => "deleted",
            };
            items.push(AcquisitionSource {
                id: source.id,
                version: source.version.to_string(),
                state: state.into(),
                status: source.status,
                spec: source
                    .spec
                    .map(AcquisitionSpec::try_from)
                    .transpose()?,
            });
        }
        Ok(Self {
            revision: view.revision,
            catalog: view
                .catalog
                .into_iter()
                .map(Connector::try_from)
                .collect::<Result<_>>()?,
            items,
            destinations: view
                .destinations
                .into_iter()
                .map(AcquisitionDestination::try_from)
                .collect::<Result<_>>()?,
        })
    }
}

fn unavailable(error: &anyhow::Error) -> FieldError {
    if let Some(rejection) = error.downcast_ref::<Rejection>() {
        let code = match rejection {
            Rejection::Conflict => "CONFLICT",
            Rejection::Quota => "SOURCE_QUOTA",
            Rejection::Transition => "SOURCE_TRANSITION",
        };
        return FieldError::new(
            rejection.to_string(),
            juniper::graphql_value!({"code": code}),
        );
    }
    FieldError::new(
        "Acquisition source unavailable",
        juniper::graphql_value!({"code": "SOURCE_UNAVAILABLE"}),
    )
}

/// The verified caller and the minimum services used by both resolvers.
pub(super) struct Principal<'a> {
    service: &'a SourceService,
    tenant: &'a str,
    user: &'a str,
    facts: &'a QueryContext,
}

impl<'a> Principal<'a> {
    pub(super) fn authenticate(ctx: &'a AppContext) -> FieldResult<Self> {
        ctx.verify_authentication()?;
        Ok(Self {
            service: &ctx.sources,
            tenant: &ctx.tenant_id,
            user: &ctx.user_id,
            facts: &ctx.authz_context,
        })
    }

    pub(super) async fn view(self) -> FieldResult<AcquisitionView> {
        self.service
            .view(self.tenant, self.user, self.facts)
            .await
            .and_then(AcquisitionView::try_from)
            .map_err(|error| unavailable(&error))
    }

    pub(super) async fn change(
        self,
        id: String,
        expected: String,
        action: String,
        spec: Option<AcquisitionSpecInput>,
    ) -> FieldResult<AcquisitionView> {
        let command = Command {
            id,
            expected,
            action,
            spec: spec
                .map(SourceSpec::try_from)
                .transpose()
                .map_err(|error| unavailable(&error))?,
        };
        self.service
            .change(self.tenant, self.user, self.facts, command)
            .await
            .and_then(AcquisitionView::try_from)
            .map_err(|error| unavailable(&error))
    }
}

#[derive(GraphQLInputObject)]
pub struct AcquisitionSpecInput {
    connector: String,
    catalog_version: String,
    connection: String,
    selection: String,
    interval_seconds: i32,
    group: String,
    pipeline_id: String,
    revision_id: String,
    source_id: String,
    ontology_id: String,
    symbol_key: String,
    file_name: String,
    media_type: String,
    classification: String,
    purpose: String,
    retention_days: i32,
}

#[derive(GraphQLObject)]
struct AcquisitionSpec {
    connector: String,
    catalog_version: String,
    connection: String,
    selection: String,
    interval_seconds: i32,
    group: String,
    pipeline_id: String,
    revision_id: String,
    source_id: String,
    ontology_id: String,
    symbol_key: String,
    file_name: String,
    media_type: String,
    classification: String,
    purpose: String,
    retention_days: i32,
}

impl TryFrom<AcquisitionSpecInput> for SourceSpec {
    type Error = anyhow::Error;

    fn try_from(value: AcquisitionSpecInput) -> Result<Self> {
        Ok(Self {
            connector: value.connector,
            catalog_version: value.catalog_version,
            connection: value.connection,
            selection: value.selection,
            interval_seconds: value.interval_seconds.try_into()?,
            group: value.group,
            pipeline_id: value.pipeline_id,
            revision_id: value.revision_id,
            source_id: value.source_id,
            ontology_id: value.ontology_id,
            symbol_key: value.symbol_key,
            file_name: value.file_name,
            media_type: value.media_type,
            classification: value.classification,
            purpose: value.purpose,
            retention_days: value.retention_days.try_into()?,
        })
    }
}

impl TryFrom<SourceSpec> for AcquisitionSpec {
    type Error = anyhow::Error;

    fn try_from(value: SourceSpec) -> Result<Self> {
        Ok(Self {
            connector: value.connector,
            catalog_version: value.catalog_version,
            connection: value.connection,
            selection: value.selection,
            interval_seconds: value.interval_seconds.try_into()?,
            group: value.group,
            pipeline_id: value.pipeline_id,
            revision_id: value.revision_id,
            source_id: value.source_id,
            ontology_id: value.ontology_id,
            symbol_key: value.symbol_key,
            file_name: value.file_name,
            media_type: value.media_type,
            classification: value.classification,
            purpose: value.purpose,
            retention_days: value.retention_days.try_into()?,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::application::test_support::AuthorizationDecision;

    struct TestContext {
        sources: SourceService,
        facts: QueryContext,
    }

    impl juniper::Context for TestContext {}

    impl TestContext {
        fn principal(&self) -> Principal<'_> {
            Principal {
                service: &self.sources,
                tenant: "team",
                user: "admin",
                facts: &self.facts,
            }
        }
    }

    struct TestQuery;

    #[juniper::graphql_object(context = TestContext)]
    impl TestQuery {
        async fn acquisition_sources(
            #[graphql(context)] ctx: &TestContext,
        ) -> FieldResult<AcquisitionView> {
            ctx.principal().view().await
        }
    }

    struct TestMutation;

    #[juniper::graphql_object(context = TestContext)]
    impl TestMutation {
        async fn change_acquisition_source(
            #[graphql(context)] ctx: &TestContext,
            id: String,
            expected_revision: String,
            action: String,
            spec: Option<AcquisitionSpecInput>,
        ) -> FieldResult<AcquisitionView> {
            ctx.principal()
                .change(id, expected_revision, action, spec)
                .await
        }
    }

    #[tokio::test]
    async fn acquisition_resolvers_enforce_access_redaction_and_conflicts()
    -> Result<()> {
        let schema = juniper::RootNode::new(
            TestQuery,
            TestMutation,
            juniper::EmptySubscription::<TestContext>::new(),
        );
        let variables = juniper::Variables::new();
        let query = "{ acquisitionSources { items {
            id state status spec { pipelineId fileName }
        } } }";
        let denied = TestContext {
            sources: SourceService::for_graphql_test(
                AuthorizationDecision::Deny,
            ),
            facts: QueryContext::default(),
        };
        let (data, errors) =
            juniper::execute(query, None, &schema, &variables, &denied)
                .await?;
        assert_eq!(serde_json::to_value(data)?, serde_json::Value::Null);
        assert_eq!(
            serde_json::to_value(errors)?.pointer("/0/extensions/code"),
            Some(&serde_json::json!("SOURCE_UNAVAILABLE"))
        );

        let admin = TestContext {
            sources: SourceService::for_graphql_test(
                AuthorizationDecision::Allow,
            ),
            facts: QueryContext::default(),
        };
        let (data, errors) =
            juniper::execute(query, None, &schema, &variables, &admin).await?;
        assert!(errors.is_empty());
        assert_eq!(
            serde_json::to_value(data)?,
            serde_json::json!({"acquisitionSources": {"items": [{
                "id":"inbox", "state":"active", "status":"unavailable",
                "spec":null
            }]}})
        );

        let mutation = r#"mutation { changeAcquisitionSource(
            id:"inbox", expectedRevision:"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
            action:"revoke"
        ) { revision } }"#;
        let (_, errors) =
            juniper::execute(mutation, None, &schema, &variables, &admin)
                .await?;
        assert_eq!(
            serde_json::to_value(errors)?.pointer("/0/extensions/code"),
            Some(&serde_json::json!("CONFLICT"))
        );
        Ok(())
    }

    #[test]
    fn acquisition_exposes_only_bounded_rejection_messages() {
        for rejection in
            [Rejection::Conflict, Rejection::Quota, Rejection::Transition]
        {
            let error = anyhow::Error::new(rejection).context("private URI");
            assert_eq!(unavailable(&error).message(), rejection.to_string());
        }
        let unknown = anyhow::anyhow!("private URI");
        assert_eq!(
            unavailable(&unknown).message(),
            "Acquisition source unavailable"
        );
    }
}
