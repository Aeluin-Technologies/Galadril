//! Serve only the two read-only Registry methods needed for one pinned route.

use std::future::{Ready, ready};

use axum::Router;
use axum::extract::Request;
use axum::routing::post;
use galadril_registry::proto;
use serde_json::json;
use tonic::server::{Grpc, UnaryService};
use tonic::{Response, Status};
use tonic_prost::ProstCodec;

pub(crate) const REVISION: &str = "0123456789abcdef0123456789abcdef";

struct Tenants;

impl UnaryService<proto::ValidateTenantsRequest> for Tenants {
    type Future = Ready<Result<Response<Self::Response>, Status>>;
    type Response = proto::ValidateTenantsResponse;

    fn call(
        &mut self,
        request: tonic::Request<proto::ValidateTenantsRequest>,
    ) -> Self::Future {
        if request.into_inner().tenant_ids != ["lab"] {
            return ready(Err(Status::permission_denied("tenant")));
        }
        ready(Ok(Response::new(proto::ValidateTenantsResponse {
            tenants: vec![proto::TenantValidation {
                tenant_id: "lab".into(),
                exists: true,
            }],
        })))
    }
}

struct Pipelines;

impl UnaryService<proto::ListPublishedPipelinesRequest> for Pipelines {
    type Future = Ready<Result<Response<Self::Response>, Status>>;
    type Response = proto::ListPipelinesResponse;

    fn call(
        &mut self,
        request: tonic::Request<proto::ListPublishedPipelinesRequest>,
    ) -> Self::Future {
        let request = request.into_inner();
        if request.tenant_id != "lab" || request.limit != 100 {
            return ready(Err(Status::permission_denied("publication")));
        }
        let definition = json!({"sources":[{
            "id":"samples", "topic":"lab.raw.samples", "parser":"csv",
            "match_pattern":r"^lab/raw/default/item-[0-9]+\.csv$",
            "group_id":"default", "content_types":["text/csv"],
            "schema_path":"text.avsc"
        }], "pipeline":[{
            "step":"work", "type":"forward", "input_from":["samples"]
        }]});
        ready(Ok(Response::new(proto::ListPipelinesResponse {
            pipelines: vec![proto::Pipeline {
                pipeline_id: "daily".into(),
                head_revision_id: REVISION.into(),
                definition_json: definition.to_string().into_bytes(),
                ..Default::default()
            }],
        })))
    }
}

pub(crate) fn router() -> Router {
    Router::new()
        .route(
            "/galadril.registry.v1.Registry/ValidateTenants",
            post(|request: Request| async move {
                Grpc::new(ProstCodec::default())
                    .unary(Tenants, request)
                    .await
            }),
        )
        .route(
            "/galadril.registry.v1.Registry/ListPublishedPipelines",
            post(|request: Request| async move {
                Grpc::new(ProstCodec::default())
                    .unary(Pipelines, request)
                    .await
            }),
        )
}
