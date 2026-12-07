//! Operator-approved resource resolver identity and projection contract.

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};

use crate::capabilities::valid_workload_alias;
use crate::source_schema::valid_sha256;

/// Exact resolver artifact approved for the query-and-alias protocol.
///
/// The symbol selects a contract. Gateway must still resolve and authorize
/// that symbol against the admitted tenant, pipeline revision, and block.
#[derive(Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ResourceResolverBinding {
    pub(crate) artifact_sha256: String,
    pub(crate) workload_alias: String,
    pub(crate) transfer_symbol: String,
    pub(crate) projection_version: u8,
}

impl ResourceResolverBinding {
    pub(crate) fn validate(&self) -> Result<()> {
        ensure!(
            valid_sha256(&self.artifact_sha256) &&
                valid_workload_alias(&self.workload_alias) &&
                self.projection_version == 1 &&
                valid_symbol_selector(&self.transfer_symbol),
            "Invalid executable resource resolver projection"
        );
        Ok(())
    }
}

fn valid_symbol_selector(value: &str) -> bool {
    if value.len() > 512 {
        return false;
    }
    let Some((module, symbol)) = value.split_once("::") else {
        return false;
    };
    module.split('.').all(valid_gol_name) &&
        symbol.split('.').count() <= 2 &&
        symbol.split('.').all(valid_gol_name)
}

fn valid_gol_name(name: &str) -> bool {
    let mut bytes = name.bytes();
    bytes
        .next()
        .is_some_and(|byte| byte.is_ascii_alphabetic() || byte == b'_') &&
        bytes.all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
}
