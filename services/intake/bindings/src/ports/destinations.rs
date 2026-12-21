//! Restrict bootstrap addresses before initializing network clients.

use anyhow::{Result, ensure};
use galadril_ingestion_bronze::config::AppConfig;

/// Match a complete checked-in deployment, never an arbitrary combination
/// of trust domains, additional brokers, URL suffixes or Camel options.
pub(super) fn validate(config: &AppConfig, gateway: &str) -> Result<()> {
    let kafka = &config.kafka;
    let s3 = &config.s3;
    let deployment = (
        config.registry.endpoint.as_str(),
        gateway,
        kafka.consumer_group.as_str(),
    );
    ensure!(
        matches!(
            deployment,
            (
                "http://127.0.0.1:50054",
                "http://127.0.0.1:8081",
                "galadril-e2e" | "galadril-pipeline"
            ) | (
                "http://registry.galadril.svc.cluster.local:50053",
                "http://gateway:8081",
                "galadril-pipeline"
            )
        ) && kafka.brokers == "redpanda:9092" &&
            kafka.schema_registry == "http://redpanda:8081" &&
            s3.endpoint == "http://rustfs:9000" &&
            s3.region == "us-east-1" &&
            s3.bucket == "lake" &&
            s3.bucket_notifications == "s3-notification",
        "Unapproved ingestion destinations"
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use galadril_ingestion_bronze::config::{
        KafkaConfig, RegistryConfig, S3Config,
    };

    use super::*;

    fn fixture() -> AppConfig {
        AppConfig {
            registry: RegistryConfig {
                endpoint: "http://127.0.0.1:50054".into(),
            },
            kafka: KafkaConfig {
                brokers: "redpanda:9092".into(),
                consumer_group: "galadril-e2e".into(),
                schema_registry: "http://redpanda:8081".into(),
            },
            s3: S3Config {
                endpoint: "http://rustfs:9000".into(),
                region: "us-east-1".into(),
                bucket: "lake".into(),
                bucket_notifications: "s3-notification".into(),
                access_key: String::new().into(),
                secret_key: String::new().into(),
            },
        }
    }

    #[test]
    fn restricts_the_full_connector_set_before_network_io() -> Result<()> {
        let local = "http://127.0.0.1:8081";
        let cluster = "http://gateway:8081";
        let mut config = fixture();
        validate(&config, local)?;
        assert!(validate(&config, cluster).is_err());
        config.kafka.consumer_group = "galadril-pipeline".into();
        validate(&config, local)?;
        config.registry.endpoint =
            "http://registry.galadril.svc.cluster.local:50053".into();
        validate(&config, cluster)?;
        assert!(validate(&config, local).is_err());
        config.kafka.consumer_group = "galadril-e2e".into();
        assert!(validate(&config, cluster).is_err());

        let changes: [fn(&mut AppConfig); 8] = [
            |c| c.kafka.brokers.push_str(",foreign:9092"),
            |c| c.kafka.consumer_group.push_str("-other"),
            |c| c.kafka.schema_registry.push_str("@foreign"),
            |c| c.registry.endpoint.push_str("/redirect"),
            |c| c.s3.endpoint.push_str("?bucket=other"),
            |c| c.s3.bucket.push_str("-staging"),
            |c| c.s3.region.push_str("-other"),
            |c| c.s3.bucket_notifications.push_str("?override=true"),
        ];
        for change in changes {
            let mut altered = fixture();
            change(&mut altered);
            assert!(validate(&altered, local).is_err());
        }
        Ok(())
    }
}
