//! Bind an opaque native permit to every exact completion field.

use sha2::{Digest, Sha256};

use super::runtime::{BeginEffects, CompleteEffects};

impl BeginEffects {
    pub(super) fn completion_hash(&self, permit: &str) -> Option<[u8; 32]> {
        completion_hash(
            [
                &self.tenant_id,
                &self.pipeline_id,
                &self.pipeline_revision_id,
                &self.block_id,
                &self.source_object_id,
                &self.admission,
                &self.context_id,
                &self.generation_id,
            ],
            permit,
        )
    }
}

impl CompleteEffects {
    pub(super) fn completion_hash(&self) -> Option<[u8; 32]> {
        completion_hash(
            [
                &self.tenant_id,
                &self.pipeline_id,
                &self.pipeline_revision_id,
                &self.block_id,
                &self.source_object_id,
                &self.admission,
                &self.context_id,
                &self.generation_id,
            ],
            &self.completion,
        )
    }
}

fn completion_hash(scope: [&str; 8], permit: &str) -> Option<[u8; 32]> {
    if permit.len() != 32 ||
        !permit.bytes().all(|byte| byte.is_ascii_hexdigit())
    {
        return None;
    }
    let mut digest = Sha256::new();
    digest.update(b"galadril-gol-native-completion:v1");
    for value in scope.into_iter().chain([permit]) {
        digest.update(u16::try_from(value.len()).ok()?.to_be_bytes());
        digest.update(value.as_bytes());
    }
    Some(digest.finalize().into())
}
