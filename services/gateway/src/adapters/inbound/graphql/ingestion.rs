//! Public logical destinations. Never disclose storage paths or protected
//! sources.

use juniper::{FieldResult, GraphQLObject};

use super::context::AppContext;
use crate::application::usecases::gol::ingestion::{
    Destination, supplied_field,
};

#[derive(GraphQLObject)]
struct UploadFormatView {
    media_type: String,
    extensions: Vec<String>,
}

#[derive(GraphQLObject)]
pub struct UploadDestinationView {
    destination: String,
    scope: String,
    group_id: Option<String>,
    capability_id: Option<String>,
    capability_version: Option<String>,
    pipeline_id: Option<String>,
    revision_id: Option<String>,
    source_id: Option<String>,
    formats: Vec<UploadFormatView>,
    max_bytes: i32,
    metadata: Vec<String>,
    effects: Vec<String>,
}

impl TryFrom<Destination> for UploadDestinationView {
    type Error = anyhow::Error;

    fn try_from(value: Destination) -> anyhow::Result<Self> {
        let contract = value.contract;
        let (scope, pipeline_id, revision_id, source_id) = match value.route {
            Some(route) => (
                "pipeline".to_owned(),
                Some(route.pipeline_id),
                Some(route.revision_id),
                Some(route.source_id),
            ),
            None => (contract.destination.clone(), None, None, None),
        };
        let formats = contract
            .formats
            .into_iter()
            .map(|format| UploadFormatView {
                media_type: format.media_type,
                extensions: format.extensions,
            })
            .collect();
        Ok(Self {
            destination: contract.destination,
            scope,
            capability_id: value.capability_id,
            capability_version: value.capability_version,
            group_id: value.group,
            pipeline_id,
            revision_id,
            source_id,
            formats,
            max_bytes: i32::try_from(contract.max_bytes)?,
            metadata: contract
                .metadata
                .into_iter()
                .filter(|key| supplied_field(key))
                .collect(),
            effects: contract.effects,
        })
    }
}

pub(super) async fn destinations(
    ctx: &AppContext,
    group: Option<&str>,
) -> FieldResult<Vec<UploadDestinationView>> {
    ctx.verify_authentication()?;
    let result = ctx
        .gol
        .upload_destinations(
            &ctx.tenant_id,
            &ctx.user_id,
            &ctx.authz_context,
            group,
        )
        .await
        .map_err(|_| {
            juniper::FieldError::from("Upload destinations unavailable")
        })?;
    ctx.verify_authentication()?;
    Ok(result
        .into_iter()
        .map(UploadDestinationView::try_from)
        .collect::<anyhow::Result<_>>()?)
}
