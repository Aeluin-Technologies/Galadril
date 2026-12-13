//! Bounded interpretation of admitted canonical GOLC metadata.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::Value;
use sha2::{Digest, Sha256};

use super::{
    InstanceBody, InstanceReference, Validated, decode_primitive,
    valid_document_id, valid_instance_id,
};
use crate::checked::Checked;
use crate::export::SymbolDescription;
use crate::validation::{Bindings, Contract, Error, Limits, Scalar};
use crate::{
    Cardinality, FieldKind, FieldRef, Primitive, Reference, SymbolKind,
    SymbolRef, TypeRef,
};

/// Checks a complete record without nominal values. References and relation
/// roles still use their declared entity identities.
///
/// # Errors
///
/// See [`validate_with_definitions`]. Named value domains require that API.
pub fn validate(
    body: &InstanceBody,
    description: &SymbolDescription,
    contract: &Contract,
) -> Result<Validated, Error> {
    validate_with_definitions(body, description, contract, &BTreeMap::new())
}

/// Validates one full replacement using an authorized, complete description
/// from `describe_instance_checked` and the same generation's owner contract.
/// The host authorizes all values, named types, endpoints and documents.
/// No identifier or declaration supplied by the proposal resolves a type.
///
/// # Errors
///
/// Rejects unknown, missing or ill-typed members, invalid evidence links,
/// unsupported domains, cardinality errors, exceeded budgets and failed
/// invariants. Does not check key uniqueness or endpoint existence.
pub fn validate_with_definitions(
    body: &InstanceBody,
    description: &SymbolDescription,
    contract: &Contract,
    definitions: &BTreeMap<SymbolRef, SymbolDescription>,
) -> Result<Validated, Error> {
    let Reference::Symbol(owner) = &description.target else {
        return Err(Error::TypeMismatch);
    };
    if contract.owner() != owner ||
        !matches!(
            description.kind,
            SymbolKind::Entity | SymbolKind::Relation
        ) ||
        (description.kind == SymbolKind::Entity &&
            !description.roles.is_empty())
    {
        return Err(Error::TypeMismatch);
    }
    check_evidence(body)?;
    let mut validator = Validator {
        definitions,
        references: Vec::new(),
        remaining: Limits::default().max_nodes,
    };
    let business_key = validator.fields(body, description)?;
    validator.roles(body, description)?;
    contract.check(
        &Facts {
            body,
            owner,
            definitions,
        },
        Limits::default(),
    )?;
    Ok(Validated {
        business_key,
        references: validator.references,
    })
}

fn check_evidence(body: &InstanceBody) -> Result<(), Error> {
    if body.fields.len() > 64 ||
        body.roles.len() > 32 ||
        body.documents.len() > 32 ||
        body.assertions.len() > 64 ||
        serde_json::to_vec(body).map_err(|_| Error::Invalid)?.len() >
            Limits::default().max_bytes
    {
        return Err(Error::Budget);
    }
    let documents: BTreeSet<_> = body.documents.iter().collect();
    if documents.len() != body.documents.len() ||
        documents.iter().any(|id| !valid_document_id(id)) ||
        body.assertions.iter().collect::<BTreeSet<_>>().len() !=
            body.assertions.len() ||
        body.assertions.iter().any(|a| {
            !body.fields.contains_key(&a.field) ||
                !documents.contains(&a.document)
        })
    {
        return Err(Error::Invalid);
    }
    Ok(())
}

struct Validator<'a> {
    definitions: &'a BTreeMap<SymbolRef, SymbolDescription>,
    references: Vec<InstanceReference>,
    remaining: usize,
}

impl Validator<'_> {
    fn fields(
        &mut self,
        body: &InstanceBody,
        description: &SymbolDescription,
    ) -> Result<Option<String>, Error> {
        let mut keys = BTreeMap::new();
        let mut seen = 0;
        for property in &description.properties {
            let name = property.name.as_str();
            let Some(value) = body.fields.get(name) else {
                match &property.kind {
                    FieldKind::Value(TypeRef::Option(_)) => continue,
                    FieldKind::OwnedAttribute { cardinality, .. }
                        if cardinality.min() == 0 =>
                    {
                        continue;
                    },
                    _ => return Err(Error::MissingBinding),
                }
            };
            seen += 1;
            match &property.kind {
                FieldKind::Key(ty) => {
                    self.value(name, value, ty, 0, true)?;
                    keys.insert(name, value);
                },
                FieldKind::Value(ty) => {
                    self.value(name, value, ty, 0, false)?
                },
                FieldKind::OwnedAttribute {
                    attribute,
                    cardinality,
                } => {
                    let values =
                        value.as_array().ok_or(Error::TypeMismatch)?;
                    cardinal(*cardinality, values.len())?;
                    let definition = resolve(self.definitions, attribute)?;
                    if definition.kind != SymbolKind::Attribute {
                        return Err(Error::TypeMismatch);
                    }
                    let ty = definition
                        .value_type
                        .as_ref()
                        .ok_or(Error::MissingBinding)?;
                    for item in values {
                        self.value(name, item, ty, 0, false)?;
                    }
                },
            }
        }
        if seen != body.fields.len() {
            return Err(Error::Invalid);
        }
        if keys.is_empty() {
            return Ok(None);
        }
        let bytes = serde_json::to_vec(&keys).map_err(|_| Error::Invalid)?;
        Ok(Some(format!("{:x}", Sha256::digest(bytes))))
    }

    fn roles(
        &mut self,
        body: &InstanceBody,
        description: &SymbolDescription,
    ) -> Result<(), Error> {
        let mut seen = 0;
        for member in &description.roles {
            let name = member.name.as_str();
            let Some(ids) = body.roles.get(name) else {
                cardinal(member.role.cardinality, 0)?;
                continue;
            };
            seen += 1;
            cardinal(member.role.cardinality, ids.len())?;
            let mut unique = BTreeSet::new();
            for id in ids {
                if !unique.insert(id) {
                    return Err(Error::Invalid);
                }
                self.reference(name, id, &member.role.entity)?;
            }
        }
        if seen != body.roles.len() {
            return Err(Error::Invalid);
        }
        Ok(())
    }

    fn reference(
        &mut self,
        member: &str,
        id: &str,
        target: &SymbolRef,
    ) -> Result<(), Error> {
        if self.references.len() >= 128 {
            return Err(Error::Budget);
        }
        if !valid_instance_id(id) {
            return Err(Error::Invalid);
        }
        self.references.push(InstanceReference {
            member: member.to_owned(),
            instance_id: id.to_owned(),
            target: target.clone(),
        });
        Ok(())
    }

    fn value(
        &mut self,
        name: &str,
        value: &Value,
        ty: &TypeRef,
        depth: usize,
        key: bool,
    ) -> Result<(), Error> {
        self.remaining = self.remaining.checked_sub(1).ok_or(Error::Budget)?;
        if depth >= 32 {
            return Err(Error::Budget);
        }
        match ty {
            TypeRef::Primitive(ty) => primitive(value, *ty, key),
            TypeRef::Option(inner) if !key => {
                if value.is_null() {
                    Ok(())
                } else {
                    self.value(name, value, inner, depth + 1, false)
                }
            },
            TypeRef::List {
                element,
                max_length,
            } if !key => {
                let items = value.as_array().ok_or(Error::TypeMismatch)?;
                if items.len() > max_length.get() as usize {
                    return Err(Error::Violation);
                }
                for item in items {
                    self.value(name, item, element, depth + 1, false)?;
                }
                Ok(())
            },
            TypeRef::Entity(target) => self.reference(
                name,
                value.as_str().ok_or(Error::TypeMismatch)?,
                target,
            ),
            TypeRef::Named(target) => {
                let definition = resolve(self.definitions, target)?;
                match definition.kind {
                    SymbolKind::Enum
                        if value.as_str().is_some_and(|s| {
                            definition.variants.contains(s)
                        }) =>
                    {
                        Ok(())
                    },
                    SymbolKind::Enum => Err(Error::TypeMismatch),
                    SymbolKind::TypeAlias => {
                        let inner = definition
                            .value_type
                            .as_ref()
                            .ok_or(Error::MissingBinding)?;
                        self.value(name, value, inner, depth + 1, key)
                    },
                    _ => Err(Error::Unsupported),
                }
            },
            _ => Err(Error::Unsupported),
        }
    }
}

fn resolve<'a>(
    definitions: &'a BTreeMap<SymbolRef, SymbolDescription>,
    target: &SymbolRef,
) -> Result<&'a SymbolDescription, Error> {
    definitions.get(target)
        .filter(|definition| matches!(&definition.target, Reference::Symbol(owner) if owner == target))
        .ok_or(Error::MissingBinding)
}

fn cardinal(bounds: Cardinality, count: usize) -> Result<(), Error> {
    let count = u32::try_from(count).map_err(|_| Error::Budget)?;
    if count < bounds.min() || bounds.max().is_some_and(|max| count > max) {
        return Err(Error::Violation);
    }
    Ok(())
}

fn primitive(value: &Value, ty: Primitive, key: bool) -> Result<(), Error> {
    match ty {
        Primitive::Unit if value.is_null() && !key => return Ok(()),
        Primitive::F32 | Primitive::F64 if key => {
            return Err(Error::Unsupported);
        },
        Primitive::Bool |
        Primitive::Char |
        Primitive::String |
        Primitive::F32 |
        Primitive::F64 => {},
        _ => {
            let text = value.as_str().ok_or(Error::TypeMismatch)?;
            if text.starts_with('+') ||
                text.starts_with("-0") ||
                (text.starts_with('0') && text.len() != 1)
            {
                return Err(Error::TypeMismatch);
            }
        },
    }
    decode_primitive(value, ty).map(|_| ())
}

struct Facts<'a> {
    body: &'a InstanceBody,
    owner: &'a SymbolRef,
    definitions: &'a BTreeMap<SymbolRef, SymbolDescription>,
}

impl Bindings for Facts<'_> {
    fn field<'a>(
        &'a self,
        base: Option<&Checked>,
        path: &[FieldRef],
        expected: &TypeRef,
    ) -> Result<Scalar<'a>, Error> {
        let [field] = path else {
            return Err(Error::Unsupported);
        };
        if base.is_some() || &field.owner != self.owner {
            return Err(Error::Unsupported);
        }
        let value = self
            .body
            .fields
            .get(field.name.as_str())
            .ok_or(Error::MissingBinding)?;
        match expected {
            TypeRef::Primitive(ty) => decode_primitive(value, *ty),
            TypeRef::Named(symbol) => {
                let definition = resolve(self.definitions, symbol)?;
                let Reference::Symbol(owner) = &definition.target else {
                    return Err(Error::TypeMismatch);
                };
                let variant = value.as_str().ok_or(Error::TypeMismatch)?;
                if definition.kind != SymbolKind::Enum ||
                    !definition.variants.contains(variant)
                {
                    return Err(Error::TypeMismatch);
                }
                Ok(Scalar::Enum { owner, variant })
            },
            _ => Err(Error::Unsupported),
        }
    }
}
