//! Canonical, in-memory schema and contracts for Galadril Ontology Language.
//!
//! Use a module version to pin references, including references to
//! declarations that will be inserted later. This lets mutually referential
//! business types share the same logical scope.
//!
//! ```
//! use galadril_ontology::{
//!     Declaration, Entity, Field, FieldKind, ModuleVersion, Named, Ontology,
//!     SymbolKind, TypeRef, Version,
//! };
//!
//! # fn main() -> Result<(), Box<dyn std::error::Error>> {
//! let module =
//!     ModuleVersion::new("industry.assets".parse()?, Version::new(1, 0, 0));
//! let machine = module.reference("Machine".parse()?);
//! let mut ontology = Ontology::new(module);
//! let mut fields = Named::new();
//! fields.insert(
//!     "replacement".parse()?,
//!     Field::new(FieldKind::Value(TypeRef::Option(Box::new(
//!         TypeRef::Entity(machine.clone()),
//!     )))),
//! )?;
//! ontology.declare(
//!     "Machine".parse()?,
//!     Declaration::Entity(Entity {
//!         fields,
//!         ..Entity::default()
//!     }),
//! )?;
//! assert_eq!(
//!     ontology.resolve_local(&machine).map(Declaration::kind),
//!     Some(SymbolKind::Entity)
//! );
//! # Ok(())
//! # }
//! ```

#![forbid(
    clippy::cast_possible_wrap,
    clippy::cast_sign_loss,
    clippy::indexing_slicing,
    clippy::string_slice,
    clippy::mem_forget
)]
// Pest emits allow(clippy::all) on its generated parser implementation.
#![cfg_attr(
    feature = "parser",
    deny(clippy::disallowed_methods, clippy::disallowed_types)
)]
#![cfg_attr(
    not(feature = "parser"),
    forbid(clippy::disallowed_methods, clippy::disallowed_types)
)]
#![forbid(unsafe_code)]
#![forbid(clippy::missing_errors_doc, clippy::missing_panics_doc)]
#![cfg_attr(not(feature = "parser"), forbid(clippy::missing_safety_doc))]
#![deny(missing_docs)]

#[cfg(feature = "archive")]
#[forbid(clippy::missing_safety_doc)]
pub mod archive;

#[cfg(feature = "authorization")]
#[forbid(clippy::missing_safety_doc)]
pub mod authorization;

#[cfg(feature = "export")]
#[forbid(clippy::missing_safety_doc)]
pub mod export;

pub mod checked;
#[cfg(feature = "archive")]
pub mod instance;
#[forbid(clippy::missing_safety_doc)]
pub mod validation;

mod declaration;
mod error;
mod expression;
mod external_type;
mod identity;
mod named;
mod ontology;
mod security;
mod value_type;

#[cfg(feature = "parser")]
#[forbid(clippy::missing_safety_doc)]
pub mod semantic;

// Pest's expansion allows a lint group that includes missing_safety_doc.
#[cfg(feature = "parser")]
pub mod syntax;

pub use declaration::{Declaration, Entity, Relation, Role};
pub use error::ModelError;
pub use expression::{
    Action, Derivation, Effect, Expression, FieldRef, Idempotence, Invariant,
    Predicate, Reference, TypedExpression, View,
};
pub use external_type::{
    AdapterContract, ExternalSchema, ExternalTypeDescriptor, ExternalTypeId,
    ExternalTypeRegistry, TypeCapability,
};
pub use identity::{
    ModuleVersion, Name, OntologyId, OntologyVersion, QualifiedName, SymbolId,
    SymbolKey, SymbolKind, SymbolRef, VersionedName,
};
pub use named::Named;
pub use ontology::{Import, ImportSelection, Ontology};
pub use security::{
    AccessBinding, Classification, ContextPolicy, FlowContract, IfcLabel,
    RelationshipPermission, SecurityContract, TransferConstraint,
};
pub use semver::{Version, VersionReq};
pub use value_type::{
    Attribute, Cardinality, EnumType, Field, FieldKind, Primitive, StructType,
    TypeAlias, TypeRef,
};
