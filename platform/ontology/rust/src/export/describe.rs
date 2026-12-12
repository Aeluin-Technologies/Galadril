//! Release only metadata whose declaration, member and named types are
//! allowed.

use std::collections::{BTreeMap, BTreeSet};

use super::model::{self, Definition, FieldKind};
use super::source::{Source, permission_result};
use super::{ExportError, Projection, Selection, access_for, is_description};
use crate::authorization::{
    Decision, Denial, PermissionProvider, TrustedRuntime,
};
use crate::{
    Cardinality, FieldRef, Name, Reference, Role, SymbolKind, SymbolRef,
    TypeRef,
};

const MAX_DESCRIPTION_MEMBERS: usize = 1024;

/// A member released after its own metadata obligations were checked.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PropertyDescription {
    /// Local name, which is itself protected metadata.
    pub name: Name,
    /// Canonical value or attribute ownership contract.
    pub kind: crate::FieldKind,
}

/// A relation participant whose target metadata is independently authorized.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RoleDescription {
    /// Role name within the authorized relation.
    pub name: Name,
    /// Exact participant type and cardinality.
    pub role: Role,
}

/// A request-scoped description, independent of source or archive encoding.
///
/// Missing and denied members are indistinguishable. This description grants
/// no right to inspect values, execute actions, or renew a retired generation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SymbolDescription {
    /// Exact declaration or field requested by the caller.
    pub target: Reference,
    /// Category of the owning declaration.
    pub kind: SymbolKind,
    /// Scalar, alias, field, or action result type when authorized.
    pub value_type: Option<TypeRef>,
    /// Independently authorized members, sorted by name.
    pub properties: Vec<PropertyDescription>,
    /// Authorized relation participants, sorted by role name.
    pub roles: Vec<RoleDescription>,
    /// Enumeration members covered by the declaration's metadata contract.
    pub variants: BTreeSet<Name>,
}

impl<R: crate::archive::RangeReader + Sync> crate::archive::ArchiveReader<R> {
    /// Describes a permitted definition without exposing raw compiler records.
    ///
    /// A declaration admits its own metadata. A field projection returns only
    /// that field and its type when authorized. An empty field selection on
    /// a declaration discovers all individually authorized fields. Roles and
    /// named value types use explicit `projection.definitions` approvals bound
    /// to real instances.
    pub async fn describe(
        &self,
        projection: &Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Option<SymbolDescription> {
        match self.describe_checked(projection, runtime, provider).await {
            Ok(value) => Some(value),
            Err(_) => {
                tracing::debug!(event.name = "gol.description.unavailable");
                None
            },
        }
    }

    /// Preserves backend failures for hosts that can retry a read.
    ///
    /// # Errors
    ///
    /// Denied members are omitted. An unavailable authority or archive read
    /// fails the entire projection so an outage cannot appear as a complete
    /// description. Returns an error when the root is denied, the definition
    /// is unsupported, or a member or type-depth bound is exceeded.
    pub async fn describe_checked(
        &self,
        projection: &Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Result<SymbolDescription, ExportError> {
        describe(self, projection, runtime, provider, false).await
    }

    /// Requires an entire entity or relation including every field and role.
    /// Use for whole-record writes to prevent a filtered schema from silently
    /// weakening constraints. Value permissions remain independent.
    ///
    /// # Errors
    ///
    /// Fails if any member is unavailable or the selection is incomplete.
    pub async fn describe_instance_checked(
        &self,
        projection: &Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Result<SymbolDescription, ExportError> {
        describe(self, projection, runtime, provider, true).await
    }
}

async fn describe(
    source: &impl Source,
    projection: &Projection,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
    complete: bool,
) -> Result<SymbolDescription, ExportError> {
    if projection.definitions.len() > MAX_DESCRIPTION_MEMBERS ||
        projection.root.fields.len() > MAX_DESCRIPTION_MEMBERS
    {
        return Err(ExportError::Unavailable);
    }
    match decision(source, projection, &projection.root, runtime, provider)
        .await?
    {
        Decision::Allow => {},
        Decision::Deny(Denial::Unavailable) => {
            return Err(ExportError::AuthorizationUnavailable);
        },
        Decision::Deny(reason) => {
            return Err(ExportError::DescriptionDenied(reason));
        },
    }
    let target = &projection.root.access.route.target;
    let definition = source.definition(owner_of(target)).await?;
    let counts = if complete {
        if !matches!(target, Reference::Symbol(_)) {
            return Err(ExportError::Unavailable);
        }
        Some(match &definition {
            Definition::Entity { fields } => (fields.len(), 0),
            Definition::Relation { fields, roles } => {
                (fields.len(), roles.len())
            },
            _ => return Err(ExportError::Unsupported),
        })
    } else {
        None
    };
    let description = match definition {
        Definition::Entity { fields } => {
            describe_record(
                source,
                projection,
                SymbolKind::Entity,
                fields,
                runtime,
                provider,
            )
            .await
        },
        Definition::Struct { fields } => {
            describe_record(
                source,
                projection,
                SymbolKind::Struct,
                fields,
                runtime,
                provider,
            )
            .await
        },
        Definition::Relation { fields, roles } => {
            check_member_count(roles.len())?;
            let mut description = describe_record(
                source,
                projection,
                SymbolKind::Relation,
                fields,
                runtime,
                provider,
            )
            .await?;
            if matches!(target, Reference::Symbol(_)) {
                description.roles = describe_roles(
                    source, projection, roles, runtime, provider,
                )
                .await?;
            }
            Ok(description)
        },
        Definition::Enum { variants } => {
            check_member_count(variants.len())?;
            Ok(SymbolDescription {
                variants,
                ..empty_description(target, SymbolKind::Enum)
            })
        },
        Definition::TypeAlias { target: ty } => {
            describe_value(
                source,
                projection,
                SymbolKind::TypeAlias,
                ty,
                runtime,
                provider,
            )
            .await
        },
        Definition::Attribute { value_type } => {
            describe_value(
                source,
                projection,
                SymbolKind::Attribute,
                value_type,
                runtime,
                provider,
            )
            .await
        },
        Definition::Action { parameters, result } => {
            describe_action(
                source, projection, parameters, result, runtime, provider,
            )
            .await
        },
        Definition::Unsupported => Err(ExportError::Unsupported),
    }?;
    if counts.is_some_and(|expected| {
        expected != (description.properties.len(), description.roles.len())
    }) {
        return Err(ExportError::Unavailable);
    }
    Ok(description)
}

fn owner_of(reference: &Reference) -> &SymbolRef {
    match reference {
        Reference::Symbol(symbol) => symbol,
        Reference::Field(field) => &field.owner,
    }
}

fn empty_description(
    target: &Reference,
    kind: SymbolKind,
) -> SymbolDescription {
    SymbolDescription {
        target: target.clone(),
        kind,
        value_type: None,
        properties: Vec::new(),
        roles: Vec::new(),
        variants: BTreeSet::new(),
    }
}

fn check_member_count(count: usize) -> Result<(), ExportError> {
    if count > MAX_DESCRIPTION_MEMBERS {
        return Err(ExportError::Limit);
    }
    Ok(())
}

fn selected_property(root: &Selection, name: &Name) -> bool {
    match &root.access.route.target {
        Reference::Field(field) => &field.name == name,
        Reference::Symbol(_) => {
            root.fields.is_empty() || root.fields.contains(name)
        },
    }
}

async fn describe_record(
    source: &impl Source,
    projection: &Projection,
    kind: SymbolKind,
    fields: BTreeMap<Name, model::Field>,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
) -> Result<SymbolDescription, ExportError> {
    check_member_count(fields.len())?;
    let root = &projection.root;
    let target = &root.access.route.target;
    let owner = owner_of(target);
    let mut description = empty_description(target, kind);

    for (name, field) in fields {
        if !selected_property(root, &name) {
            continue;
        }
        let access = access_for(
            &root.access,
            FieldRef::new(owner.clone(), name.clone()).into(),
            root.access.route.operation,
        );
        if !source.permitted(&access, runtime, provider).await? {
            continue;
        }

        let ty = match &field.kind {
            FieldKind::Key(ty) | FieldKind::Value(ty) => ty.clone(),
            FieldKind::OwnedAttribute { attribute, .. } => {
                TypeRef::Named(attribute.clone())
            },
        };
        if !type_allowed(source, projection, &ty, runtime, provider).await? {
            continue;
        }
        let kind = match field.kind {
            FieldKind::Key(ty) => crate::FieldKind::Key(ty),
            FieldKind::Value(ty) => crate::FieldKind::Value(ty),
            FieldKind::OwnedAttribute {
                attribute,
                cardinality,
            } => crate::FieldKind::OwnedAttribute {
                attribute,
                cardinality: Cardinality::new(
                    cardinality.min,
                    cardinality.max,
                )
                .map_err(|_| ExportError::Unavailable)?,
            },
        };
        if matches!(target, Reference::Field(_)) {
            description.value_type = Some(ty);
        }
        description
            .properties
            .push(PropertyDescription { name, kind });
    }
    Ok(description)
}

async fn describe_roles(
    source: &impl Source,
    projection: &Projection,
    roles: BTreeMap<Name, model::Role>,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
) -> Result<Vec<RoleDescription>, ExportError> {
    let mut released = Vec::new();
    for (name, role) in roles {
        if type_allowed(
            source,
            projection,
            &TypeRef::Entity(role.entity.clone()),
            runtime,
            provider,
        )
        .await?
        {
            released.push(RoleDescription {
                name,
                role: Role::new(
                    role.entity,
                    Cardinality::new(
                        role.cardinality.min,
                        role.cardinality.max,
                    )
                    .map_err(|_| ExportError::Unavailable)?,
                ),
            });
        }
    }
    Ok(released)
}

async fn describe_value(
    source: &impl Source,
    projection: &Projection,
    kind: SymbolKind,
    value: TypeRef,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
) -> Result<SymbolDescription, ExportError> {
    let mut description =
        empty_description(&projection.root.access.route.target, kind);
    if type_allowed(source, projection, &value, runtime, provider).await? {
        description.value_type = Some(value);
    }
    Ok(description)
}

async fn describe_action(
    source: &impl Source,
    projection: &Projection,
    parameters: BTreeMap<Name, TypeRef>,
    result: TypeRef,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
) -> Result<SymbolDescription, ExportError> {
    check_member_count(parameters.len())?;
    let mut description = describe_value(
        source,
        projection,
        SymbolKind::Action,
        result,
        runtime,
        provider,
    )
    .await?;
    let root = &projection.root;

    // Parameter names belong to the action signature. Named parameter types
    // are still governed by the independently authorized type projections.
    for (name, ty) in parameters {
        if !selected_property(root, &name) ||
            !type_allowed(source, projection, &ty, runtime, provider)
                .await?
        {
            continue;
        }
        if matches!(&root.access.route.target, Reference::Field(_)) {
            description.value_type = Some(ty.clone());
        }
        description.properties.push(PropertyDescription {
            name,
            kind: crate::FieldKind::Value(ty),
        });
    }
    Ok(description)
}

async fn type_allowed(
    source: &impl Source,
    projection: &Projection,
    mut ty: &TypeRef,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
) -> Result<bool, ExportError> {
    // Type expressions contain one nested element, so bounded iteration avoids
    // recursive futures and a heap allocation for every optional/list wrapper.
    for _ in 0..32 {
        match ty {
            TypeRef::Option(inner) | TypeRef::List { element: inner, .. } => {
                ty = inner
            },
            TypeRef::Named(symbol) | TypeRef::Entity(symbol) => {
                let Some(selection) = projection.definitions.get(symbol)
                else {
                    return Ok(false);
                };
                if selection.access.route.target !=
                    Reference::Symbol(symbol.clone())
                {
                    return Ok(false);
                }
                return permission_result(
                    decision(source, projection, selection, runtime, provider)
                        .await?,
                );
            },
            TypeRef::Primitive(_) | TypeRef::External(_) => return Ok(true),
        }
    }
    Err(ExportError::Limit)
}

async fn decision(
    source: &impl Source,
    projection: &Projection,
    selection: &Selection,
    runtime: &(impl TrustedRuntime + Sync),
    provider: &(impl PermissionProvider + Sync),
) -> Result<Decision, ExportError> {
    let root = &projection.root.access;
    let access = &selection.access;
    let owner = owner_of(&access.route.target);
    if !is_description(access.route.operation) ||
        root.route.operation != access.route.operation ||
        root.instance.tenant != access.instance.tenant ||
        root.destination != access.destination ||
        root.purpose != access.purpose ||
        owner != &access.instance.owner
    {
        return Err(ExportError::Unavailable);
    }
    source.decision(access, runtime, provider).await
}
