//! Check pure invariants only after the reader validates the complete JSON
//! shape.

use galadril_ontology::authorization::Access;
use galadril_ontology::checked::{Checked, Value as CheckedValue};
use galadril_ontology::export::{GolValidation, GolValidator};
use galadril_ontology::instance::decode_primitive;
use galadril_ontology::validation::{
    Bindings, Contract, Error, Limits, Scalar,
};
use galadril_ontology::{FieldRef, TypeRef};
use serde_json::Value;

/// Binds borrowed proposal fields to the types in the reader-pinned contract.
pub(super) struct Business<'a> {
    contract: Contract,
    value: &'a Value,
}

impl<'a> Business<'a> {
    /// The reader must first admit the complete proposal shape.
    pub fn new(contract: Contract, value: &'a Value) -> Self {
        Self { contract, value }
    }
}

impl Bindings for Business<'_> {
    fn field<'a>(
        &'a self,
        base: Option<&Checked>,
        path: &[FieldRef],
        expected: &TypeRef,
    ) -> Result<Scalar<'a>, Error> {
        let [field] = path else {
            return Err(Error::Unsupported);
        };
        if base.is_some() || &field.owner != self.contract.owner() {
            return Err(Error::Unsupported);
        }
        let value = self
            .value
            .get(field.name.as_str())
            .ok_or(Error::MissingBinding)?;
        match expected {
            TypeRef::Primitive(primitive) => {
                decode_primitive(value, *primitive)
            },
            TypeRef::Named(expected) => {
                let owner = self
                    .contract
                    .predicates()
                    .iter()
                    .find_map(|predicate| {
                        enum_owner(predicate.body(), expected)
                    })
                    .ok_or(Error::Unsupported)?;

                Ok(Scalar::Enum {
                    owner,
                    variant: value.as_str().ok_or(Error::TypeMismatch)?,
                })
            },
            _ => Err(Error::Unsupported),
        }
    }
}

fn enum_owner<'a>(
    checked: &'a Checked,
    expected: &galadril_ontology::SymbolRef,
) -> Option<&'a galadril_ontology::SymbolRef> {
    if let TypeRef::Named(owner) = &checked.ty &&
        owner == expected
    {
        return Some(owner);
    }
    match &checked.value {
        CheckedValue::Unary(_, inner) => enum_owner(inner, expected),
        CheckedValue::Binary(first, rest) => enum_owner(first, expected)
            .or_else(|| {
                rest.iter()
                    .find_map(|(_, value)| enum_owner(value, expected))
            }),
        CheckedValue::Field {
            base: Some(base), ..
        } => enum_owner(base, expected),
        _ => None,
    }
}

impl GolValidator for Business<'_> {
    async fn validate(
        &self,
        target: &Access,
        proposal: &Value,
    ) -> GolValidation {
        // The worker passes the same immutable proposal to both checks.
        if super::owner(&target.route.target)
            .is_ok_and(|owner| owner == self.contract.owner()) &&
            (std::ptr::eq(proposal, self.value) || proposal == self.value) &&
            self.contract.check(self, Limits::default()).is_ok()
        {
            GolValidation::Accepted
        } else {
            GolValidation::Rejected
        }
    }
}

#[cfg(test)]
mod tests {
    use galadril_ontology::authorization::{Instance, Operation, Route};
    use galadril_ontology::checked::{BinaryOp, UnaryOp};
    use galadril_ontology::{ModuleVersion, Primitive, Version};
    use serde_json::json;

    use super::*;

    fn field_contract() -> anyhow::Result<(Contract, FieldRef)> {
        let module = ModuleVersion::new(
            "tests.business".parse()?,
            Version::new(1, 0, 0),
        );
        let owner = module.reference("Record".parse()?);
        let wire =
            serde_json::to_vec(&json!({ "owner": owner, "predicates": [] }))?;
        let contract = Contract::decode(&wire, Limits::default())?;
        let field = FieldRef::new(owner, "value".parse()?);

        Ok((contract, field))
    }

    #[test]
    fn business_field_preserves_exact_scalar_domains() -> anyhow::Result<()> {
        let cases = [
            (json!(true), Primitive::Bool, Ok(Scalar::Bool(true))),
            (json!("text"), Primitive::String, Ok(Scalar::String("text"))),
            (json!(-128), Primitive::I8, Ok(Scalar::I8(i8::MIN))),
            (json!(128), Primitive::I8, Err(Error::TypeMismatch)),
            (json!(-32768), Primitive::I16, Ok(Scalar::I16(i16::MIN))),
            (json!(i32::MAX), Primitive::I32, Ok(Scalar::I32(i32::MAX))),
            (json!(i64::MIN), Primitive::I64, Ok(Scalar::I64(i64::MIN))),
            (
                json!(i128::MIN.to_string()),
                Primitive::I128,
                Ok(Scalar::I128(i128::MIN)),
            ),
            (
                json!(u128::MAX.to_string()),
                Primitive::U128,
                Ok(Scalar::U128(u128::MAX)),
            ),
            (json!(255), Primitive::U8, Ok(Scalar::U8(u8::MAX))),
            (json!(65535), Primitive::U16, Ok(Scalar::U16(u16::MAX))),
            (json!(u32::MAX), Primitive::U32, Ok(Scalar::U32(u32::MAX))),
            (json!(u64::MAX), Primitive::U64, Ok(Scalar::U64(u64::MAX))),
            (json!(-1), Primitive::U128, Err(Error::TypeMismatch)),
            (json!("256"), Primitive::U8, Err(Error::TypeMismatch)),
            (json!("é"), Primitive::Char, Ok(Scalar::Char('é'))),
            (json!("e\u{301}"), Primitive::Char, Err(Error::TypeMismatch)),
            (json!(1.5), Primitive::F32, Ok(Scalar::F32(1.5))),
            (json!(1e40), Primitive::F32, Err(Error::TypeMismatch)),
            (json!(1e40), Primitive::F64, Ok(Scalar::F64(1e40))),
        ];

        for (value, primitive, expected) in cases {
            let (contract, field) = field_contract()?;
            let proposal = json!({ "value": value });
            let business = Business::new(contract, &proposal);

            assert_eq!(
                business.field(None, &[field], &primitive.into()),
                expected,
                "value {value} with expected primitive {primitive:?}",
            );
        }

        Ok(())
    }

    #[test]
    fn business_field_enforces_owner_and_presence() -> anyhow::Result<()> {
        let (contract, field) = field_contract()?;
        let proposal = json!({});
        let business = Business::new(contract, &proposal);
        let expected = Primitive::Bool.into();

        assert_eq!(
            business.field(None, std::slice::from_ref(&field), &expected),
            Err(Error::MissingBinding),
        );
        assert_eq!(
            business.field(None, &[], &expected),
            Err(Error::Unsupported)
        );

        let other_revision = ModuleVersion::new(
            "tests.business".parse()?,
            Version::new(2, 0, 0),
        );
        let other_owner = other_revision.reference("Record".parse()?);
        let wrong_owner = FieldRef::new(other_owner, field.name);
        assert_eq!(
            business.field(None, &[wrong_owner], &expected),
            Err(Error::Unsupported),
        );

        Ok(())
    }

    #[tokio::test]
    async fn business_invariant_uses_only_the_pinned_enum_and_proposal()
    -> anyhow::Result<()> {
        let module = ModuleVersion::new(
            "tests.business".parse()?,
            Version::new(1, 0, 0),
        );
        let owner = module.reference("Record".parse()?);
        let state = module.reference("State".parse()?);
        let field = FieldRef::new(owner.clone(), "status".parse()?);
        let state_type = TypeRef::Named(state.clone());
        let status = Checked {
            ty: state_type.clone(),
            value: CheckedValue::Field {
                base: None,
                path: vec![field.clone()],
            },
        };
        let ready = Checked {
            ty: state_type.clone(),
            value: CheckedValue::Variant(state.clone(), "Ready".parse()?),
        };
        let comparison = Checked {
            ty: Primitive::Bool.into(),
            value: CheckedValue::Binary(
                Box::new(status),
                vec![(BinaryOp::NotEqual, ready)],
            ),
        };
        let predicate = Checked {
            ty: Primitive::Bool.into(),
            value: CheckedValue::Unary(
                vec![UnaryOp::Not],
                Box::new(comparison),
            ),
        };
        let wire = serde_json::to_vec(&json!({
            "owner": owner,
            "predicates": [{ "name": "tests.business.ReadyToApply", "body": predicate }],
        }))?;
        let contract = Contract::decode(&wire, Limits::default())?;
        let target = Access {
            route: Route::new(owner.clone(), Operation::Write),
            instance: Instance {
                tenant: "tenant".into(),
                owner,
                id: "record".into(),
            },
            destination: "tests.business.Store".parse()?,
            purpose: "tests.business.Update".parse()?,
        };

        let proposal = json!({ "status": "Ready" });
        let business = Business::new(contract.clone(), &proposal);
        assert_eq!(
            business.field(None, std::slice::from_ref(&field), &state_type),
            Ok(Scalar::Enum {
                owner: &state,
                variant: "Ready",
            }),
        );
        let later = ModuleVersion::new(
            "tests.business".parse()?,
            Version::new(2, 0, 0),
        );
        let later_state = TypeRef::Named(later.reference("State".parse()?));
        assert_eq!(
            business.field(None, &[field], &later_state),
            Err(Error::Unsupported),
        );
        assert!(matches!(
            business.validate(&target, &proposal).await,
            GolValidation::Accepted,
        ));
        let equal_proposal = proposal.clone();
        assert!(matches!(
            business.validate(&target, &equal_proposal).await,
            GolValidation::Accepted,
        ));

        let other = json!({ "status": "Pending" });
        assert!(matches!(
            business.validate(&target, &other).await,
            GolValidation::Rejected,
        ));
        let opposing = Business::new(contract, &other);
        assert!(matches!(
            opposing.validate(&target, &other).await,
            GolValidation::Rejected,
        ));

        let later_target = Access {
            route: Route::new(
                later.reference("Record".parse()?),
                Operation::Write,
            ),
            ..target
        };
        assert!(matches!(
            business.validate(&later_target, &proposal).await,
            GolValidation::Rejected,
        ));

        Ok(())
    }
}
