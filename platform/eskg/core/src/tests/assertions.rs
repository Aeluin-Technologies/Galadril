use super::*;
/// Approved fixture dictionary keyed by complete typed addresses. Only the
/// explicit alias shares its representative with another exact reference.
fn fixture_binding(address: &Address, cut: u64) -> Result<Binding, Error> {
    let current = reference(Kind::Entity, "7", "2")?;
    let entries = [
        (
            Address::Exact(reference(Kind::Entity, "a", "1")?),
            "entity-a",
        ),
        (
            Address::Exact(reference(Kind::Entity, "b", "1")?),
            "entity-b",
        ),
        (
            Address::Exact(reference(Kind::Entity, "c", "1")?),
            "entity-c",
        ),
        (
            Address::Exact(reference(Kind::Entity, "7", "1")?),
            "entity-seven-first",
        ),
        (
            Address::Exact(reference(Kind::Entity, "alias", "1")?),
            "entity-seven-first",
        ),
        (Address::Exact(current.clone()), "entity-seven-second"),
        (
            Address::Exact(Ref::new(
                "tenant",
                "other",
                Kind::Entity,
                "7",
                "1",
            )?),
            "other-seven",
        ),
        (Address::AtCut(current.stable().clone()), "stable-seven"),
    ];
    let (_, canonical) = entries
        .iter()
        .find(|(candidate, _)| candidate == address)
        .ok_or(Error::InvalidTuple)?;
    let resolved = match address {
        Address::Exact(target) => target.clone(),
        Address::AtCut(_) if cut == 1 => current,
        Address::AtCut(_) => return Err(Error::Unavailable),
    };
    Ok(Binding {
        resolved: Some(resolved),
        role_index: 0,
        ordered: false,
        canonical: Key::new(canonical)?,
    })
}

struct Fixture;
impl ValidateTuple for Fixture {
    fn validate(
        &self,
        request: &TupleRequest<'_>,
    ) -> Result<Vec<Binding>, Error> {
        let claim = request.claim;
        if claim.predicate.revision() != "active" ||
            request.context.minimum_profile.as_str() != "fixture" ||
            claim.terms.len() != 3
        {
            return Err(Error::Denied);
        }
        let mut bindings = Vec::new();
        for term in &claim.terms {
            let Term::Address(role) = term else {
                return Err(Error::InvalidTuple);
            };
            if role.role() != "member" {
                return Err(Error::InvalidTuple);
            }
            bindings
                .push(fixture_binding(role.address(), request.context.cut)?);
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

fn entity_report(
    target: Address,
    polarity: Polarity,
) -> Result<Assertion, Error> {
    let mut report = claim(["a", "b", "7"])?;
    report.polarity = polarity;
    if polarity == Polarity::Negative {
        report.reference = reference(Kind::Assertion, "b", "1")?;
    }
    report.terms.truncate(2);
    report
        .terms
        .push(Term::Address(RoleOccurrence::new("member", 2, target)?));
    let context = BindingContext {
        tenant: Key::new("tenant")?,
        scope: Key::new("read")?,
        cut: 1,
        minimum_profile: Key::new("fixture")?,
    };
    bind(report, &context, &Fixture)
}

#[test]
fn exact_terms_distinguish_issuers_and_revisions() -> Result<(), Error> {
    let seven = reference(Kind::Entity, "7", "1")?;
    let report = entity_report(Address::Exact(seven), Polarity::Positive)?;
    for other in [
        Ref::new("tenant", "other", Kind::Entity, "7", "1")?,
        reference(Kind::Entity, "7", "2")?,
    ] {
        let contrary =
            entity_report(Address::Exact(other), Polarity::Negative)?;
        assert!(!report.opposes_at(&contrary, 0));
    }
    Ok(())
}

#[test]
fn approved_rewrite_preserves_original_resolution() -> Result<(), Error> {
    let report = entity_report(
        Address::Exact(reference(Kind::Entity, "7", "1")?),
        Polarity::Positive,
    )?;
    let alias = reference(Kind::Entity, "alias", "1")?;
    let contrary =
        entity_report(Address::Exact(alias.clone()), Polarity::Negative)?;
    assert!(report.opposes_at(&contrary, 0));
    assert_eq!(
        contrary.bindings().last().and_then(|b| b.resolved.as_ref()),
        Some(&alias)
    );
    Ok(())
}

#[test]
fn stable_comparison_retains_the_exact_cut_manifest() -> Result<(), Error> {
    let seven = reference(Kind::Entity, "7", "2")?;
    let address = Address::AtCut(seven.stable().clone());
    let report = entity_report(address.clone(), Polarity::Positive)?;
    let contrary = entity_report(address, Polarity::Negative)?;
    assert!(report.opposes_at(&contrary, 0));
    assert_eq!(
        report.bindings().last().and_then(|b| b.resolved.as_ref()),
        Some(&seven)
    );
    assert!(!report.opposes_at(
        &entity_report(Address::Exact(seven), Polarity::Negative)?,
        0
    ));
    Ok(())
}

#[test]
fn tuple_binding_preserves_structural_kind_and_epistemic_mode()
-> Result<(), Error> {
    let context = BindingContext {
        tenant: Key::new("tenant")?,
        scope: Key::new("read")?,
        cut: 1,
        minimum_profile: Key::new("fixture")?,
    };
    for (kind, mode) in [
        (Kind::Relation, Mode::Statement),
        (Kind::Event, Mode::Statement),
        (Kind::Observation, Mode::Observation),
        (Kind::DerivedKnowledge, Mode::Deduction),
        (Kind::Hypothesis, Mode::Hypothesis),
    ] {
        let mut proposal = claim(["a", "a", "b"])?;
        proposal.reference = reference(kind, "same", "one")?;
        proposal.mode = mode;
        let bound = bind(proposal.clone(), &context, &Fixture)?;
        assert_eq!(bound.claim(), &proposal);
        proposal.mode = if mode == Mode::Deduction {
            Mode::Hypothesis
        } else {
            Mode::Deduction
        };
        assert_eq!(
            bind(proposal, &context, &Fixture),
            Err(Error::InvalidTuple)
        );
    }
    Ok(())
}
