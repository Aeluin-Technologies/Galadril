//! Bounded resolution of an immutable writer from a published source release.

use std::sync::Arc;
use std::time::Duration;

use anyhow::{Result, anyhow, ensure};
use apache_avro::{Schema, to_avro_datum, to_value};
use galadril_registry::source_schema::SourceSchema;
use moka::future::Cache;
use schema_registry_converter::async_impl::schema_registry::{
    SrSettings, get_schema_by_id_and_type, post_schema,
};
use schema_registry_converter::schema_registry_common::{
    SchemaType, SuppliedSchema, get_payload,
};
use serde_json::Value;

use super::{AvroJson, avro_publication_error};
use crate::domain::ports::{InvalidRecord, PublishedAvro};

const MAX_CACHED_WRITERS: u64 = 32;
const SCHEMA_TIMEOUT: Duration = Duration::from_secs(5);

pub(super) struct SourceWriters {
    settings: SrSettings,
    writers: Cache<String, Arc<Writer>>,
}

struct Writer {
    id: u32,
    schema: Schema,
}

impl SourceWriters {
    pub(super) fn new(settings: SrSettings) -> Self {
        let writers =
            Cache::builder().max_capacity(MAX_CACHED_WRITERS).build();
        Self { settings, writers }
    }

    pub(super) async fn encode(
        &self,
        source: &PublishedAvro,
        payload: &Value,
    ) -> Result<Vec<u8>> {
        let writer = self
            .writers
            .try_get_with(
                source.identity().sha256().to_owned(),
                self.register_exact(source),
            )
            .await
            .map_err(|error| anyhow!("{error}"))?;
        writer.encode(payload)
    }

    async fn register_exact(
        &self,
        source: &PublishedAvro,
    ) -> Result<Arc<Writer>> {
        let identity = source.identity();
        let registration = tokio::time::timeout(SCHEMA_TIMEOUT, async {
            let registered = post_schema(
                &self.settings,
                format!("galadril-source-{}", identity.sha256()),
                SuppliedSchema {
                    name: Some(identity.fullname().to_owned()),
                    schema_type: SchemaType::Avro,
                    schema: source.document().to_owned(),
                    references: Vec::new(),
                    properties: None,
                    tags: None,
                },
            )
            .await?;
            get_schema_by_id_and_type(
                registered.id,
                &self.settings,
                SchemaType::Avro,
            )
            .await
        })
        .await
        .map_err(|_| anyhow!("intake.avro.registry_request"))?
        .map_err(|error| avro_publication_error(&error))?;
        ensure!(
            registration.references.is_empty(),
            "intake.avro.schema_reference"
        );
        let (actual, schema) =
            SourceSchema::compile_avro(&registration.schema)
                .map_err(|_| anyhow!("intake.avro.schema_definition"))?;
        ensure!(actual == *identity, "intake.avro.schema_identity_mismatch");
        Ok(Arc::new(Writer {
            id: registration.id,
            schema,
        }))
    }
}

impl Writer {
    fn encode(&self, payload: &Value) -> Result<Vec<u8>> {
        let datum = to_value(AvroJson(payload))
            .map_err(|_| InvalidRecord)?
            .resolve(&self.schema)
            .map_err(|_| InvalidRecord)?;
        let bytes =
            to_avro_datum(&self.schema, datum).map_err(|_| InvalidRecord)?;
        Ok(get_payload(self.id, bytes))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn mismatched_records_never_disclose_payloads_or_trigger_infrastructure_retries()
    -> Result<()> {
        let writer = Writer {
            id: 42,
            schema: Schema::parse_str(
                r#"{"type":"record","name":"Reading","fields":[{"name":"value","type":"long"}]}"#,
            )?,
        };
        assert!(!writer.encode(&serde_json::json!({"value":42}))?.is_empty());
        let Err(error) =
            writer.encode(&serde_json::json!({"value":"private-data"}))
        else {
            anyhow::bail!("wrong type accepted")
        };
        assert!(error.is::<InvalidRecord>());
        assert!(!format!("{error:?}").contains("private-data"));
        Ok(())
    }
}
