//! Broker adapters for the Rust oracle.

mod consumer;
mod producer;

pub use consumer::KafkaConsumerAdapter;
pub use galadril_ingestion_bronze::adapters::spi::kafka::{
    SchemaCodec, decode_notification, ensure_topic, provision,
};
pub use producer::KafkaProducerAdapter;
