//! Concrete GOL instances bound to one immutable compiled definition.
//!
//! The wire records are untrusted until the host checks their pins, ownership
//! and authorization, validates their contents, and verifies all references
//! and key uniqueness in the transaction. No record carries a permission.
//! Values and evidence deliberately have no derived `Debug` implementation.

#[cfg(feature = "export")]
mod check;
mod lifecycle;
mod record;
mod scalar;

#[cfg(test)]
#[path = "../../tests/support/instances/mod.rs"]
mod tests;

#[cfg(feature = "export")]
pub use check::{validate, validate_with_definitions};
pub use lifecycle::transition;
pub use record::{
    Assertion, DefinitionPin, Instance, InstanceBody, InstanceReference,
    Validated, valid_document_id, valid_instance_id,
};
pub use scalar::decode_primitive;
