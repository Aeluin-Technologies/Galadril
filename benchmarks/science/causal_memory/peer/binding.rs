//! Two exact incidence roles. The static owner implements only the fixture
//! vocabulary. It carries no deployed GOL definitions or owner credentials.

use eskg_core::{
    Address, Binding, BindingContext, Claim, Error, Key, Kind, Ref,
    RoleOccurrence, Term, TupleRequest, ValidateTuple, bind,
};

use super::wire::Row;
use super::{DOMAIN, TENANT, pin};

struct Roles<'a>(Row<'a>);

impl ValidateTuple for Roles<'_> {
    fn validate(
        &self,
        request: &TupleRequest<'_>,
    ) -> Result<Vec<Binding>, Error> {
        let row = self.0;
        let claim = request.claim;
        if request.context.cut != row.generation
            || claim.reference
                != pin(Kind::Assertion, row.key, row.generation)?
            || claim.predicate
                != pin(Kind::Definition, row.tuple.predicate, 1)?
            || claim.environment != pin(Kind::Concept, row.tuple.context, 1)?
            || claim.mode != row.tuple.mode
            || claim.polarity != row.tuple.sign
            || claim.extent != row.tuple.extent
            || !claim.competitors.is_empty()
            || claim.sources.as_slice() != [pin(Kind::Source, row.source, 1)?]
        {
            return Err(Error::InvalidTuple);
        }
        let [subject, object] = claim.terms.as_slice() else {
            return Err(Error::InvalidTuple);
        };
        if subject.position() != ("subject", 0)
            || object.position() != ("object", 0)
        {
            return Err(Error::InvalidTuple);
        }
        [(0, row.tuple.subject), (1, row.tuple.object)]
            .into_iter()
            .map(|(role_index, name)| {
                Ok(Binding {
                    resolved: Some(pin(Kind::Entity, name, 1)?),
                    role_index,
                    ordered: true,
                    canonical: Key::new(name)?,
                })
            })
            .collect()
    }
}

fn term(role: &str, name: &str) -> Result<Term, Error> {
    let target = Address::Exact(pin(Kind::Entity, name, 1)?);
    Ok(Term::Address(RoleOccurrence::new(role, 0, target)?))
}

/// Retain the checked order and all definition, context and entity pins.
pub(super) fn controls(row: Row<'_>, output: Ref) -> Result<Vec<Ref>, Error> {
    let tuple = row.tuple;
    let claim = Claim {
        reference: output,
        predicate: pin(Kind::Definition, tuple.predicate, 1)?,
        terms: vec![
            term("subject", tuple.subject)?,
            term("object", tuple.object)?,
        ],
        polarity: tuple.sign,
        mode: tuple.mode,
        extent: tuple.extent,
        environment: pin(Kind::Concept, tuple.context, 1)?,
        competitors: Vec::new(),
        sources: vec![pin(Kind::Source, row.source, 1)?],
    };
    let context = BindingContext {
        tenant: Key::new(TENANT)?,
        scope: Key::new(DOMAIN)?,
        cut: row.generation,
        minimum_profile: Key::new("synthetic_pair")?,
    };
    let assertion = bind(claim, &context, &Roles(row))?;
    let mut pins = vec![
        assertion.claim().predicate.clone(),
        assertion.claim().environment.clone(),
    ];
    for item in assertion.bindings() {
        pins.push(item.resolved.clone().ok_or(Error::InvalidTuple)?);
    }
    Ok(pins)
}
