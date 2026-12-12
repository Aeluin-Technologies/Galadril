//! A vector and its exact inference profile are a single search operand.

use anyhow::{Result, ensure};
use galadril_registry::domain::embedding::EmbeddingProfile;

/// Only matching model, preprocessing and precision profiles are comparable.
pub struct ProfiledEmbedding {
    profile: EmbeddingProfile,
    vector: Box<[f32; 1024]>,
}

impl ProfiledEmbedding {
    /// Validates a model response without padding or truncating its vector.
    ///
    /// # Errors
    ///
    /// Rejects noncanonical fingerprints, invalid dimensions and degenerate
    /// vectors.
    pub fn new(profile: EmbeddingProfile, vector: Vec<f32>) -> Result<Self> {
        ensure!(
            profile.dimension() == 1024 &&
                matches!(profile.metric(), "cosine" | "l2"),
            "Unsupported entity profile"
        );
        let norm_squared = vector
            .iter()
            .map(|value| f64::from(*value).powi(2))
            .sum::<f64>();
        ensure!(
            vector.len() == 1024 && (norm_squared - 1.).abs() <= 1e-4,
            "Invalid embedding"
        );
        let vector = vector
            .into_boxed_slice()
            .try_into()
            .map_err(|_| anyhow::anyhow!("Invalid dimension"))?;
        Ok(Self { profile, vector })
    }

    pub fn contract(&self) -> &EmbeddingProfile {
        &self.profile
    }

    pub fn profile(&self) -> &str {
        self.profile.space_id()
    }

    pub fn as_slice(&self) -> &[f32] {
        self.vector.as_slice()
    }
}

#[cfg(test)]
pub(crate) fn fixture() -> Result<EmbeddingProfile> {
    Ok(serde_json::from_str(include_str!(
        "../../../../platform/pipeline/tests/fixtures/embedding_profile.json"
    ))?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_matching_dimension_alone_is_insufficient() -> Result<()> {
        for invalid in [
            vec![0.; 1024],
            vec![1.; 1024],
            vec![1.; 1023],
            vec![1.; 1025],
            vec![f32::INFINITY; 1024],
            vec![f32::NAN; 1024],
        ] {
            assert!(ProfiledEmbedding::new(fixture()?, invalid).is_err());
        }
        let query = ProfiledEmbedding::new(fixture()?, vec![0.03125; 1024])?;
        assert_ne!(
            query.contract().index().execution_id(),
            query.contract().query().execution_id()
        );
        Ok(())
    }
}
