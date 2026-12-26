//! Simulated IAM and broker handoff authority. Resolve every incoming
//! publication against live Registry before Vision can consult the ledger.

use galadril_execution_protocol::digest;
use galadril_vision::authorization::{
    AuthorizationPort, Begin, Completed, Finish, IssueBody, IssueResponse,
    Lease, LookupBody, LookupResponse, NativeSealBody, OpenBody,
    PermitResponse, RestoreBody, ResumeBody, ResumedAdmission,
};
use galadril_vision::gol::GolError;
use gol_linkage_fixture::{ANCHOR, LinkedPair, TENANT};
use serde::de::DeserializeOwned;
use serde_json::{Value, json};

pub(super) struct Gateway {
    registry: LinkedPair,
    approved: [u8; 32],
}

fn reply<T: DeserializeOwned>(value: Value) -> Result<T, GolError> {
    serde_json::from_value(value).map_err(|_| GolError::Unavailable)
}

impl Gateway {
    pub(super) fn new(registry: LinkedPair, wire: &[u8]) -> Self {
        Self {
            registry,
            approved: digest(wire),
        }
    }

    async fn live(&self) -> Result<(), GolError> {
        let active = self
            .registry
            .runtime()
            .await
            .map_err(|_| GolError::Denied)?;
        if digest(&active) != self.approved {
            return Err(GolError::Denied);
        }
        Ok(())
    }
}

impl AuthorizationPort for Gateway {
    async fn open_admission(
        &self,
        evidence: &OpenBody<'_>,
    ) -> Result<Lease, GolError> {
        let body = serde_json::to_value(evidence)
            .map_err(|_| GolError::Unavailable)?;
        if body.get("metadataTarget").is_none_or(Value::is_null) {
            self.live().await?;
        }
        reply(
            json!({"tenantId":TENANT,"contextId":"fixture","generationId":self.registry.generation,
            "symbols":[{"key":ANCHOR,"kind":"entity"}]}),
        )
    }

    async fn resume_lineage(
        &self,
        _: &ResumeBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        reply(json!({"admission":"0123456789abcdef0123456789abcdef"}))
    }

    async fn begin_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        let body = serde_json::to_value(evidence)
            .map_err(|_| GolError::Unavailable)?;
        let receipt = body
            .pointer("/effects/0/handoff")
            .filter(|v| !v.is_null())
            .map(|_| "fixture-lineage");
        reply(
            json!({"allowed":true,"permit":"test-permit","receipts":[receipt]}),
        )
    }

    async fn begin_attested_transfer(
        &self,
        _: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        Err(GolError::Denied)
    }

    async fn finish_transfer(
        &self,
        _: &Finish<'_>,
    ) -> Result<Completed, GolError> {
        reply(json!({"allowed":true}))
    }

    async fn authorize_lookup(
        &self,
        evidence: &LookupBody<'_>,
    ) -> Result<LookupResponse, GolError> {
        self.live().await?;
        let body = serde_json::to_value(evidence)
            .map_err(|_| GolError::Unavailable)?;
        let verified = body
            .get("inputDigest")
            .is_some_and(|field| !field.is_null());
        reply(json!({"allowed":true,"inputVerified":verified}))
    }

    async fn issue_checkpoint(
        &self,
        _: &IssueBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        reply(json!({"checkpoint":"fixture-checkpoint"}))
    }

    async fn restore_checkpoint(
        &self,
        _: &RestoreBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        reply(json!({"admission":"0123456789abcdef0123456789abcdef"}))
    }

    async fn seal_native_recovery(
        &self,
        _: &NativeSealBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        Err(GolError::Denied)
    }
}
