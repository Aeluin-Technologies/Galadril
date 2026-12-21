//! Storage notification and Avro codecs for the Intake binding.

mod notification;
mod schema;

pub use notification::decode_notification;
pub use schema::SchemaCodec;
