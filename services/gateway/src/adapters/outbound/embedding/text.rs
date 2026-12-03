//! Fake embedding generator used to unblock development.
//!
//! This adapter produces a deterministic 1024-d embedding where the first few
//! dimensions are derived from the input bytes and the rest are zeros.

use anyhow::Result;

use crate::application::ports::embedding_generator::{
    Embedding1024, EmbeddingGenerator,
};

/// Deterministic fake embedding generator.
#[derive(Debug, Default, Clone, Copy)]
pub struct FakeEmbeddingGenerator;

impl FakeEmbeddingGenerator {
    /// Creates a new [`FakeEmbeddingGenerator`].
    pub fn new() -> Self {
        Self
    }

    /// Maps bounded input bytes into a deterministic development vector.
    fn embed_deterministic(text: &str) -> Embedding1024 {
        let mut out = [0.0_f32; 1024];

        for (dimension, byte) in out.iter_mut().zip(text.bytes().take(64)) {
            *dimension = f32::from(byte) / 255.0;
        }

        out
    }
}

#[async_trait::async_trait]
impl EmbeddingGenerator for FakeEmbeddingGenerator {
    /// Produces the deterministic development embedding for a text query.
    async fn embed_text(&self, text: &str) -> Result<Embedding1024> {
        Ok(Self::embed_deterministic(text))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn development_embedding_bounds_the_utf8_byte_prefix() -> Result<()>
    {
        let input = format!("{}é!", "a".repeat(63));
        let output = FakeEmbeddingGenerator::new().embed_text(&input).await?;
        let (prefix, padding) = output.split_at(64);
        let (last, leading) = prefix
            .split_last()
            .ok_or_else(|| anyhow::anyhow!("No input dimensions"))?;

        assert!(
            leading
                .iter()
                .all(|value| *value == f32::from(b'a') / 255.0)
        );
        assert_eq!(*last, 195.0 / 255.0);
        assert!(padding.iter().all(|value| *value == 0.0));
        Ok(())
    }
}
