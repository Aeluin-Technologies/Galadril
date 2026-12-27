//! Synthetic host responses exercise structural admission, never credentials.

use std::cell::Cell;

use eskg_core::{BindingContext, Error, Key, Kind, Ref};
use galadril_ontology::authorization::{
    AuthorityRevision, CedarInput, Flow, RelationshipInput,
    SecurityEnvironment,
};
use galadril_ontology::instance::{
    DefinitionPin, Instance, InstanceReference,
};
use galadril_ontology::{Classification, Version, VersionedName};
use serde_json::json;

use crate::{Host, Manifest, Model, Target};

type Test = Result<(), Error>;

fn compile() -> Result<Model, Error> {
    let authority = |name: &str, tag| -> Result<_, Error> {
        Ok(AuthorityRevision::new(
            VersionedName::new(
                name.parse().map_err(|_| Error::InvalidKey)?,
                Version::new(1, 0, 0),
            ),
            [tag; 32],
        ))
    };
    let mut profile = SecurityEnvironment::new(
        authority("fixture.profile", 1)?,
        Flow::new(Classification::Restricted),
    );
    profile.relationship = Some(RelationshipInput::new(
        authority("fixture.relationship", 2)?,
        authority("fixture.bridge", 3)?,
    ));
    let mut cedar = CedarInput::new(
        authority("fixture.cedar", 4)?,
        "IAM::Actor".parse().map_err(|_| Error::InvalidKey)?,
        "",
    );
    cedar.schemas.push("namespace IAM { entity Actor; }".into());
    profile.cedar = Some(cedar);
    Model::compile(&profile)
}

fn id(n: u32) -> String {
    format!("00000000-0000-4000-8000-{n:012}")
}

fn fixture(model: &Model) -> Result<(Manifest, Ref, Instance), Error> {
    let pin = DefinitionPin {
        ontology_id: "eskg.canonical".into(),
        module_version: "1.0.0".into(),
        source_revision: "source_v1".into(),
        generation: "a".repeat(32),
        sha256: model.digest().into(),
        symbol: "Relation".into(),
        kind: "relation".into(),
    };
    let manifest = Manifest {
        model: galadril_ontology::ModuleVersion::new(
            "fixture.models".parse().map_err(|_| Error::InvalidKey)?,
            Version::new(1, 0, 0),
        )
        .reference("Acquisition".parse().map_err(|_| Error::InvalidKey)?),
        definition: Ref::new(
            "tenant",
            "owner",
            Kind::Definition,
            "Relation",
            "manifest_1",
        )?,
        pin: pin.clone(),
        workspace: Key::new("workspace")?,
        installation: Key::new("installation")?,
        context: BindingContext {
            tenant: Key::new("tenant")?,
            scope: Key::new("approved")?,
            cut: 7,
            minimum_profile: Key::new("closed")?,
        },
    };
    let address = Ref::new("tenant", "owner", Kind::Relation, &id(1), "1")?;
    let instance = Instance {
        tenant_id: "tenant".into(),
        workspace_id: "workspace".into(),
        installation_id: "installation".into(),
        instance_id: id(1),
        revision: 1,
        definition: pin,
        actor_id: "actor".into(),
        state: "active".into(),
        body: serde_json::from_value(json!({
            "fields":{"objectId":id(1),"priceMinor":"9007199254740993","currency":"EUR"},
            "roles":{"buyer":[id(2)],"seller":[id(3),id(4)],"target":[id(5)],"occurrence":[id(6)]}
        })).map_err(|_| Error::InvalidTuple)?,
    };
    Ok((manifest, address, instance))
}

#[derive(Default)]
struct Fixture {
    revoked: bool,
    wrong_pin: bool,
    wrong_kind: bool,
    calls: Cell<usize>,
    resolutions: Cell<usize>,
}

impl Host for Fixture {
    fn check(
        &self,
        manifest: &Manifest,
        _: &Ref,
        _: &Instance,
        resolved: Option<&[Target]>,
    ) -> Test {
        self.calls.set(self.calls.get() + 1);
        if manifest.definition.revision() != "manifest_1" ||
            manifest.context.cut != 7 ||
            self.revoked && resolved.is_some()
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn resolve(
        &self,
        manifest: &Manifest,
        link: &InstanceReference,
    ) -> Result<Target, Error> {
        self.resolutions.set(self.resolutions.get() + 1);
        let mut pin = manifest.pin.clone();
        let (symbol, kind) = match link.member.as_str() {
            "occurrence" if !self.wrong_kind => ("Event", Kind::Event),
            "responsible" => ("Agent", Kind::Agent),
            "origin" => ("Source", Kind::Source),
            "capture" | "derivation" | "activity" => {
                ("Activity", Kind::Activity)
            },
            "claim" | "conclusion" => ("Assertion", Kind::Assertion),
            "observation" => ("Observation", Kind::Observation),
            "premises" => ("Evidence", Kind::Evidence),
            _ => ("Entity", Kind::Entity),
        };
        pin.symbol = symbol.into();
        pin.kind = "entity".into();
        if self.wrong_pin {
            pin.generation = "b".repeat(32);
        }
        Ok(Target {
            address: Ref::new(
                "tenant",
                "owner",
                kind,
                &link.instance_id,
                "8",
            )?,
            pin,
        })
    }
}

#[test]
fn acquisition_preserves_typed_occurrences_and_requires_live_review() -> Test {
    let model = compile()?;
    let (manifest, address, row) = fixture(&model)?;
    let host = Fixture::default();
    let checked = model.admit(&manifest, &address, &row, &host)?;
    assert_eq!(host.calls.get(), 2);
    assert_eq!(checked.links().len(), 5);
    assert_eq!(checked.address(), &address);
    let seller_ids: Vec<_> = checked
        .links()
        .iter()
        .filter(|(link, _)| link.member == "seller")
        .map(|(_, exact)| exact.key().to_owned())
        .collect();
    assert_eq!(seller_ids, [id(3), id(4)]);
    for denied in [
        Fixture {
            revoked: true,
            ..Fixture::default()
        },
        Fixture {
            wrong_pin: true,
            ..Fixture::default()
        },
        Fixture {
            wrong_kind: true,
            ..Fixture::default()
        },
    ] {
        assert!(model.admit(&manifest, &address, &row, &denied).is_err());
    }
    Ok(())
}

#[test]
fn invalid_values_and_roles_cannot_pass_as_partial_tuples() -> Test {
    let model = compile()?;
    let (manifest, address, row) = fixture(&model)?;
    let rejects = |bad: &Instance| {
        model
            .admit(&manifest, &address, bad, &Fixture::default())
            .is_err()
    };
    for invalid in [
        json!(42),
        json!("-1"),
        json!("01"),
        json!("18446744073709551616"),
    ] {
        let mut bad = row.clone();
        bad.body.fields.insert("priceMinor".into(), invalid);
        assert!(rejects(&bad));
    }
    for sellers in [vec![], vec![id(3), id(3)], (3..36).map(id).collect()] {
        let mut bad = row.clone();
        bad.body.roles.insert("seller".into(), sellers);
        assert!(rejects(&bad));
    }
    let mut missing = row.clone();
    missing.body.roles.remove("occurrence");
    assert!(rejects(&missing));
    let mut extra = row;
    extra.body.roles.insert("alias".into(), vec![id(3)]);
    assert!(rejects(&extra));
    Ok(())
}

#[test]
fn scope_and_archive_identity_are_independently_pinned() -> Test {
    let model = compile()?;
    let (mut manifest, address, row) = fixture(&model)?;
    let changes: [fn(&mut Instance); 7] = [
        |item| item.definition.source_revision.push('x'),
        |item| item.definition.generation = "b".repeat(32),
        |item| item.definition.module_version = "2.0.0".into(),
        |item| item.tenant_id.push('x'),
        |item| item.workspace_id.push('x'),
        |item| item.installation_id.push('x'),
        |item| item.revision += 1,
    ];
    for change in changes {
        let mut other = row.clone();
        change(&mut other);
        assert!(
            model
                .admit(&manifest, &address, &other, &Fixture::default())
                .is_err()
        );
    }
    let mut forged = row;
    manifest.pin.sha256 = "f".repeat(64);
    forged.definition = manifest.pin.clone();
    assert!(
        model
            .admit(&manifest, &address, &forged, &Fixture::default())
            .is_err()
    );
    Ok(())
}

fn entity(
    model: &Model,
    symbol: &str,
    kind: Kind,
    fields: serde_json::Value,
) -> Result<(Manifest, Ref, Instance), Error> {
    let (mut manifest, _, mut row) = fixture(model)?;
    row.definition.symbol = symbol.into();
    row.definition.kind = "entity".into();
    manifest.pin = row.definition.clone();
    manifest.definition =
        Ref::new("tenant", "owner", Kind::Definition, symbol, "manifest_1")?;
    let address = Ref::new("tenant", "owner", kind, &id(1), "1")?;
    row.body = serde_json::from_value(serde_json::Value::Object(
        [("fields".into(), fields)].into_iter().collect(),
    ))
    .map_err(|_| Error::InvalidTuple)?;
    row.body.fields.insert("objectId".into(), json!(id(1)));
    Ok((manifest, address, row))
}

#[test]
fn endpoint_budget_precedes_resolution_and_preserves_role_occurrences() -> Test
{
    let model = compile()?;
    for count in [64, 65] {
        let host = Fixture::default();
        let members: Vec<_> = (2..2 + count).map(id).collect();
        let (manifest, address, row) = entity(
            &model,
            "Event",
            Kind::Event,
            json!({"eventKind":"purchase","startMicros":"1","endMicros":"2","participants":members}),
        )?;
        let result = model.admit(&manifest, &address, &row, &host);
        if count == 64 {
            assert_eq!(result?.links().len(), 64);
        } else {
            assert!(matches!(result, Err(Error::Budget)));
            assert_eq!(host.resolutions.get(), 0);
        }
    }
    let (manifest, address, mut row) = fixture(&model)?;
    row.body = serde_json::from_value(json!({
        "fields":{"objectId":id(1),"priceMinor":"900","currency":"EUR"},
        "roles":{"buyer":[id(2)],"seller":[id(3)],"target":[id(2)],"occurrence":[id(6)]}
    })).map_err(|_| Error::InvalidTuple)?;
    let checked =
        model.admit(&manifest, &address, &row, &Fixture::default())?;
    assert_eq!(
        checked
            .links()
            .iter()
            .filter(|(_, r)| r.key() == id(2))
            .count(),
        2
    );
    Ok(())
}

#[test]
fn every_entity_uses_a_compiler_contract() -> Test {
    let model = compile()?;
    let host = Fixture::default();
    for (name, kind, fields) in [
        (
            "Entity",
            Kind::Entity,
            json!({"identityKind":"organization"}),
        ),
        (
            "Source",
            Kind::Source,
            json!({"origin":"journal","material":"edition.7"}),
        ),
        ("Agent", Kind::Agent, json!({"principal":"author"})),
        (
            "Activity",
            Kind::Activity,
            json!({"responsible":id(2),"procedure":"method.1","inputManifest":"cut.7","commandId":"command.1"}),
        ),
        (
            "Observation",
            Kind::Observation,
            json!({"origin":id(2),"capture":id(3),"subject":id(4),"payload":"obs.1","observedMicros":"-1","producedMicros":"0","recordedMicros":"9007199254740993","knownMicros":i64::MAX.to_string()}),
        ),
        (
            "Event",
            Kind::Event,
            json!({"eventKind":"purchase","startMicros":"1","endMicros":"2","participants":[id(2),id(3),id(4)]}),
        ),
        (
            "Assertion",
            Kind::Assertion,
            json!({"statementId":"2","proposition":"purchase.7","attitude":"Refute","startMicros":"1","endMicros":"2"}),
        ),
        (
            "Evidence",
            Kind::Evidence,
            json!({"claim":id(2),"observation":id(3),"justification":"group.2","supports":false}),
        ),
        (
            "Hypothesis",
            Kind::Hypothesis,
            json!({"statementId":"3","proposition":"purchase.8","protocol":"analysis.3","candidates":"set.3","startMicros":"1","endMicros":"2"}),
        ),
        (
            "DerivedKnowledge",
            Kind::DerivedKnowledge,
            json!({"conclusion":id(2),"derivation":id(3),"premises":[id(4),id(5)],"ruleRevision":"rule.1","supportManifest":"supports.1"}),
        ),
        (
            "Revision",
            Kind::Revision,
            json!({"activity":id(2),"changeManifest":"change.2","recordedMicros":"1","knownMicros":"2","reason":"correction"}),
        ),
    ] {
        let (manifest, address, mut row) = entity(&model, name, kind, fields)?;
        assert!(
            model.admit(&manifest, &address, &row, &host).is_ok(),
            "{name}"
        );
        row.body
            .fields
            .insert("undeclared".into(), json!("not accepted"));
        assert!(model.admit(&manifest, &address, &row, &host).is_err());
    }
    Ok(())
}

#[test]
fn contribution_requires_the_same_statement_model_extent_and_sign() -> Test {
    use galadril_ontology::knowledge::Revision;
    let model = compile()?;
    let (manifest, address, mut row) = entity(
        &model,
        "Assertion",
        Kind::Assertion,
        json!({"statementId":"2","proposition":"purchase.7","attitude":"Refute","startMicros":"1","endMicros":"2"}),
    )?;
    let host = Fixture::default();
    let checked = model.admit(&manifest, &address, &row, &host)?;
    let body: galadril_ontology::instance::InstanceBody = serde_json::from_value(json!({"fields":{
        "modelModule":"fixture.models","modelName":"Acquisition","modelVersion":"1.0.0",
        "statementId":"2","revision":"1","attitude":"Refute","basis":"Assertion",
        "startMicros":"1","endMicros":"2","producedMicros":"3","recordedMicros":"4"
    }})).map_err(|_| Error::InvalidTuple)?;
    let revision = Revision::decode(&body).map_err(|_| Error::InvalidTuple)?;
    checked.check_contribution(&revision)?;
    for (name, value) in [
        ("modelVersion", "2.0.0"),
        ("statementId", "3"),
        ("endMicros", "3"),
        ("attitude", "Support"),
    ] {
        let mut other = body.clone();
        other.fields.insert(name.into(), json!(value));
        let other =
            Revision::decode(&other).map_err(|_| Error::InvalidTuple)?;
        assert!(checked.check_contribution(&other).is_err());
    }
    for value in ["Hypothesis", "Withdraw", "NotAnAttitude"] {
        row.body.fields.insert("attitude".into(), json!(value));
        assert!(model.admit(&manifest, &address, &row, &host).is_err());
    }
    Ok(())
}
