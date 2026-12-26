use super::*;

struct Fixture;
impl ValidateTuple for Fixture {
    fn validate(
        &self,
        request: &TupleRequest<'_>,
    ) -> Result<Vec<Binding>, Error> {
        let claim = request.claim;
        if claim.predicate.revision() != "active"
            || request.context.minimum_profile.as_str() != "fixture"
            || claim.terms.len() != 3
        {
            return Err(Error::Denied);
        }
        let mut bindings = Vec::new();
        for term in &claim.terms {
            let Term::Address(role) = term else {
                return Err(Error::InvalidTuple);
            };
            let Address::Exact(target) = role.address() else {
                return Err(Error::InvalidTuple);
            };
            if target.kind() != Kind::Entity || role.role() != "member" {
                return Err(Error::InvalidTuple);
            }
            bindings.push(Binding {
                resolved: Some(target.clone()),
                role_index: 0,
                ordered: false,
                canonical: Key::new(target.key())?,
            });
        }
        Ok(bindings)
    }
}
fn claim(keys: [&str; 3]) -> Result<Claim, Error> {
    let mut terms = Vec::new();
    for (ordinal, key) in (0_u32..).zip(keys) {
        terms.push(Term::Address(RoleOccurrence::new(
            "member",
            ordinal,
            Address::Exact(reference(Kind::Entity, key, "1")?),
        )?));
    }
    Ok(Claim {
        reference: reference(Kind::Assertion, "a", "1")?,
        predicate: reference(Kind::Definition, "relation", "active")?,
        terms,
        polarity: Polarity::Positive,
        mode: Mode::Statement,
        extent: Extent::From(0),
        environment: reference(Kind::Run, "world", "1")?,
        competitors: vec![],
        sources: vec![reference(Kind::Evidence, "source", "1")?],
    })
}
#[test]
fn opposing_reports_preserve_original_terms_and_multiplicity()
-> Result<(), Error> {
    let context = BindingContext {
        tenant: Key::new("tenant")?,
        scope: Key::new("read")?,
        cut: 1,
        minimum_profile: Key::new("fixture")?,
    };
    let first = bind(claim(["a", "a", "b"])?, &context, &Fixture)?;
    let mut reverse = claim(["b", "a", "a"])?;
    reverse.reference = reference(Kind::Assertion, "b", "1")?;
    reverse.polarity = Polarity::Negative;
    let second = bind(reverse.clone(), &context, &Fixture)?;
    assert!(first.opposes_at(&second, 0));
    assert!(!first.opposes_at(&second, -1));
    assert_ne!(first.claim().terms, second.claim().terms);
    reverse.terms = claim(["b", "a", "b"])?.terms;
    assert!(!first.opposes_at(&bind(reverse.clone(), &context, &Fixture)?, 0));
    reverse.predicate = reference(Kind::Definition, "relation", "stale")?;
    assert_eq!(bind(reverse, &context, &Fixture), Err(Error::Denied));
    Ok(())
}

struct Substitute;
impl ValidateTuple for Substitute {
    fn validate(
        &self,
        request: &TupleRequest<'_>,
    ) -> Result<Vec<Binding>, Error> {
        let mut bindings = Fixture.validate(request)?;
        if let Some(row) = bindings.last_mut() {
            row.resolved = Some(reference(Kind::Entity, "forged", "1")?);
        }
        Ok(bindings)
    }
}
#[test]
fn rejects_partial_invalid_and_substituted_incidence() -> Result<(), Error> {
    let context = BindingContext {
        tenant: Key::new("tenant")?,
        scope: Key::new("read")?,
        cut: 1,
        minimum_profile: Key::new("fixture")?,
    };
    let source = claim(["a", "b", "c"])?;
    assert_eq!(
        bind(source.clone(), &context, &Substitute),
        Err(Error::InvalidTuple)
    );
    let foreign = Ref::new("foreign", "installation", Kind::Entity, "c", "1")?;
    let unsupported = Term::Literal(Box::new(Literal {
        role: Key::new("member")?,
        ordinal: 2,
        datatype: reference(Kind::Definition, "length", "1")?,
        value: Key::new("2")?,
        unit: Some(reference(Kind::Definition, "second", "1")?),
    }));
    for (term, cause) in [
        (
            Term::Address(RoleOccurrence::new(
                "member",
                2,
                Address::Exact(foreign),
            )?),
            Error::Scope,
        ),
        (
            Term::Address(RoleOccurrence::new(
                "member",
                3,
                Address::Exact(reference(Kind::Entity, "c", "1")?),
            )?),
            Error::InvalidTuple,
        ),
        (
            Term::Address(RoleOccurrence::new(
                "member",
                2,
                Address::Exact(reference(Kind::Event, "c", "1")?),
            )?),
            Error::InvalidTuple,
        ),
        (unsupported, Error::InvalidTuple),
    ] {
        let mut wrong = source.clone();
        wrong.terms.truncate(2);
        wrong.terms.push(term);
        assert_eq!(bind(wrong, &context, &Fixture), Err(cause));
    }
    Ok(())
}
