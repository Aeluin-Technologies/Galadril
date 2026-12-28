//! Controlled Gateway port for failure injection. No production credentials.

use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, Ordering};

use galadril_vision::authorization::*;
use galadril_vision::gol::GolError;
use serde::de::DeserializeOwned;
use serde_json::{Value, json};

pub(super) const ADMISSION: &str = "0123456789abcdef0123456789abcdef";

#[derive(Default)]
pub(super) struct Gateway {
    pub fail_issue: AtomicBool,
    pub issuing: tokio::sync::Notify,
    pub interrupt: tokio::sync::Notify,
    pub issued: Mutex<Vec<Value>>,
    pub restored: AtomicBool,
}

fn reply<T: DeserializeOwned>(value: Value) -> Result<T, GolError> {
    serde_json::from_value(value).map_err(|_| GolError::Unavailable)
}

impl AuthorizationPort for &Gateway {
    async fn open_admission(
        &self,
        _: &OpenBody<'_>,
    ) -> Result<Lease, GolError> {
        reply(
            json!({"tenantId":"tenant0","contextId":"local","generationId":"test",
            "symbols":[{"key":"trial::Study","kind":"entity"}]}),
        )
    }

    async fn resume_lineage(
        &self,
        _: &ResumeBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        reply(json!({"admission":ADMISSION}))
    }

    async fn begin_transfer(
        &self,
        _: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        reply(json!({"allowed":true,"permit":"test","receipts":[null]}))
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
        _: &LookupBody<'_>,
    ) -> Result<LookupResponse, GolError> {
        reply(json!({"allowed":true,"inputVerified":false}))
    }

    async fn issue_checkpoint(
        &self,
        request: &IssueBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        let body = serde_json::to_value(request)
            .map_err(|_| GolError::Unavailable)?;
        let hash = body.get("resultHash").ok_or(GolError::Invalid)?;
        self.issued
            .lock()
            .map_err(|_| GolError::Unavailable)?
            .push(hash.clone());
        if self.fail_issue.swap(false, Ordering::SeqCst) {
            self.issuing.notify_one();
            self.interrupt.notified().await;
            return Err(GolError::Unavailable);
        }
        reply(json!({"checkpoint":"sealed-in-fixture"}))
    }

    async fn restore_checkpoint(
        &self,
        request: &RestoreBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        let body = serde_json::to_value(request)
            .map_err(|_| GolError::Unavailable)?;
        let issued = self.issued.lock().map_err(|_| GolError::Unavailable)?;
        if issued.is_empty() ||
            issued.last() != body.get("resultHash") ||
            body.get("checkpoint") != Some(&json!("sealed-in-fixture"))
        {
            return Err(GolError::Denied);
        }
        self.restored.store(true, Ordering::SeqCst);
        reply(json!({"admission":ADMISSION}))
    }

    async fn seal_native_recovery(
        &self,
        _: &NativeSealBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        Err(GolError::Denied)
    }
}
