//! Canonical data-only snapshots match the native inference asset manifest.

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use sha2::{Digest, Sha256};

use crate::domain::models::{ModelArtifact, digest};

const EMBEDDING: &str = "Qwen3-Embedding-0.6B-Q8_0.gguf";
const GENERATION: &str = "model.gguf";
const RERANKER: &str = "qwen3-reranker-0.6b-q8_0.gguf";
const PRIVATE_FILES: [&str; 5] = [
    "config.json",
    "gliner_config.json",
    "model.safetensors",
    "spm.model",
    "tokenizer_config.json",
];
const BGE: &str = "onnx/model_quantized.onnx";

pub(super) struct SnapshotManifest(BTreeMap<String, String>);

impl SnapshotManifest {
    pub(super) fn parse(
        bytes: &[u8],
        runtime: &str,
        artifact: &ModelArtifact,
        platform: bool,
    ) -> Result<Self> {
        let map: BTreeMap<String, String> = serde_json::from_slice(bytes)?;
        ensure!(
            serde_json::to_vec(&map)? == bytes,
            "Noncanonical model manifest"
        );
        Self::checked(map, runtime, artifact, platform)
    }

    pub(super) fn checked(
        map: BTreeMap<String, String>,
        runtime: &str,
        artifact: &ModelArtifact,
        platform: bool,
    ) -> Result<Self> {
        artifact.validate()?;
        ensure!(
            (1..=256).contains(&map.len()) &&
                map.iter()
                    .all(|(file, sha)| allowed(file, runtime, platform) &&
                        digest(sha)),
            "Unsupported model snapshot"
        );
        ensure!(
            format!("{:x}", Sha256::digest(serde_json::to_vec(&map)?)) ==
                artifact.weights,
            "Snapshot identity mismatch"
        );
        let tokenizer = match runtime {
            "gliner" if platform && map.len() == PRIVATE_FILES.len() => {
                "spm.model"
            },
            "llama-gguf" => GENERATION,
            "qwen3" => EMBEDDING,
            "qwen-reranker" => RERANKER,
            "bge" | "qwen3-vl" => "tokenizer.json",
            _ => anyhow::bail!("Unapproved runtime"),
        };
        ensure!(
            map.get(tokenizer) == Some(&artifact.tokenizer),
            "Tokenizer mismatch"
        );
        if runtime == "qwen3-vl" {
            ensure!(
                ["config.json", "tokenizer_config.json"]
                    .iter()
                    .all(|file| map.contains_key(*file)) &&
                    map.keys().any(|file| file.ends_with(".safetensors")) &&
                    map.get("processor_config.json")
                        .or_else(|| map.get("preprocessor_config.json")) ==
                        Some(&artifact.preprocessing),
                "Invalid multimodal snapshot"
            );
        } else {
            ensure!(
                (runtime != "bge" || map.contains_key(BGE)) &&
                    format!("{:x}", Sha256::digest(runtime.as_bytes())) ==
                        artifact.preprocessing,
                "Invalid runtime assets"
            );
        }
        Ok(Self(map))
    }

    pub(super) fn files(&self) -> impl Iterator<Item = (&str, &str)> {
        self.0
            .iter()
            .map(|(name, digest)| (name.as_str(), digest.as_str()))
    }
}

pub(super) fn allowed(name: &str, runtime: &str, platform: bool) -> bool {
    match runtime {
        "gliner" if platform => PRIVATE_FILES.contains(&name),
        "llama-gguf" => name == GENERATION,
        "qwen3" => name == EMBEDDING,
        "qwen-reranker" => name == RERANKER,
        "bge" => matches!(name, BGE | "tokenizer.json"),
        "qwen3-vl" if platform => {
            matches!(
                name,
                "config.json" |
                    "tokenizer.json" |
                    "tokenizer_config.json" |
                    "special_tokens_map.json" |
                    "model.safetensors.index.json" |
                    "generation_config.json" |
                    "processor_config.json" |
                    "preprocessor_config.json" |
                    "vocab.json" |
                    "added_tokens.json" |
                    "merges.txt" |
                    "vocab.txt" |
                    "tokenizer.model" |
                    "chat_template.json" |
                    "video_preprocessor_config.json" |
                    "model.safetensors"
            ) || numbered_shard(name)
        },
        _ => false,
    }
}

fn numbered_shard(name: &str) -> bool {
    name.strip_prefix("model-")
        .and_then(|tail| tail.strip_suffix(".safetensors"))
        .and_then(|pair| pair.split_once("-of-"))
        .is_some_and(|(part, total)| {
            [part, total].iter().all(|item| {
                item.len() == 5 && item.bytes().all(|b| b.is_ascii_digit())
            })
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn private_snapshot_requires_exact_operator_assets() -> Result<()> {
        let files = [
            "config.json",
            "gliner_config.json",
            "model.safetensors",
            "spm.model",
            "tokenizer_config.json",
        ];
        let mut map: BTreeMap<String, String> = files
            .into_iter()
            .map(|name| {
                (
                    name.to_owned(),
                    format!("{:x}", Sha256::digest(name.as_bytes())),
                )
            })
            .collect();
        let admit = |map: &BTreeMap<String, String>,
                     platform,
                     tokenizer: String|
         -> Result<()> {
            let bytes = serde_json::to_vec(map)?;
            let artifact = ModelArtifact {
                version: "v1".into(),
                license: "Apache-2.0".into(),
                tokenizer,
                weights: format!("{:x}", Sha256::digest(&bytes)),
                preprocessing: format!("{:x}", Sha256::digest(b"gliner")),
            };
            SnapshotManifest::parse(&bytes, "gliner", &artifact, platform)?;
            Ok(())
        };
        let tokenizer = format!("{:x}", Sha256::digest(b"spm.model"));
        admit(&map, true, tokenizer.clone())?;
        assert!(admit(&map, false, tokenizer.clone()).is_err());
        assert!(admit(&map, true, "b".repeat(64)).is_err());
        for file in files {
            let mut short = map.clone();
            short.remove(file);
            assert!(admit(&short, true, tokenizer.clone()).is_err());
        }
        map.insert("custom.py".into(), "a".repeat(64));
        assert!(admit(&map, true, tokenizer).is_err());
        Ok(())
    }
}
