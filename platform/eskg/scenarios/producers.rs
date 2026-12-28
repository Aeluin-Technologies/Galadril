//! Test-only issuer keys, compiled publication and bounded producer messages.

use eskg_core::{BindingContext, Error, Key, Kind, Ref};
use eskg_gol::{Host, Manifest, Model, Target};
use galadril_ontology::authorization::{
    AuthorityRevision, CedarInput, Flow, RelationshipInput,
    SecurityEnvironment,
};
use galadril_ontology::certification::{self, Pin};
use galadril_ontology::deduction::{self, Engine, Reference, Scope};
use galadril_ontology::instance::{
    DefinitionPin, Instance, InstanceReference,
};
use galadril_ontology::knowledge::{
    Attitude, History, RecordedAt, Revision, ValidAt,
};
use galadril_ontology::rules::{Polarity, Program};
use galadril_ontology::{
    Classification, ModuleVersion, Version, VersionedName,
};
use ring::signature::{
    ED25519, Ed25519KeyPair, KeyPair, Signature, UnparsedPublicKey,
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use crate::{Result, item};

fn seed(case: usize, operation: u64) -> Result<[u8; 32]> {
    let mut sha = Sha256::new();
    for field in [
        "eskg-study-v1",
        "producers",
        &case.to_string(),
        "0",
        &operation.to_string(),
    ] {
        sha.update(
            u64::try_from(field.len())
                .map_err(|_| Error::Budget)?
                .to_be_bytes(),
        );
        sha.update(field.as_bytes());
    }
    Ok(sha.finalize().into())
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Publisher {
    Vision,
    Linkage,
    Amarth,
}

impl Publisher {
    fn principal(self) -> &'static str {
        match self {
            Self::Vision => "vision-fixture",
            Self::Linkage => "li-eskg-fixture",
            Self::Amarth => "amarth-fixture",
        }
    }

    fn key(self) -> Result<Ed25519KeyPair> {
        // Public deterministic test seeds only. No deployment key material.
        let seed = Sha256::digest(self.principal().as_bytes());
        Ed25519KeyPair::from_seed_unchecked(&seed).map_err(|_| Error::Denied)
    }

    fn envelope(self, case: usize, cut: u64, bytes: &[u8]) -> Result<Vec<u8>> {
        Ok([
            seed(case, cut)?.as_slice(),
            self.principal().as_bytes(),
            bytes,
        ]
        .concat())
    }

    pub(super) fn sign(
        self,
        case: usize,
        cut: u64,
        bytes: &[u8],
    ) -> Result<Signature> {
        Ok(self.key()?.sign(&self.envelope(case, cut, bytes)?))
    }

    pub(super) fn verify(
        self,
        case: usize,
        cut: u64,
        bytes: &[u8],
        signature: &Signature,
    ) -> Result<()> {
        UnparsedPublicKey::new(&ED25519, self.key()?.public_key())
            .verify(&self.envelope(case, cut, bytes)?, signature.as_ref())
            .map_err(|_| Error::Denied)
    }
}
pub(super) fn compile(generation: u8) -> Result<Model> {
    let authority = |name: &str, tag| -> Result<_> {
        Ok(AuthorityRevision::new(
            VersionedName::new(
                name.parse().map_err(|_| Error::InvalidKey)?,
                Version::new(1, 0, 0),
            ),
            [tag; 32],
        ))
    };
    let mut profile = SecurityEnvironment::new(
        authority("fixture.profile", generation)?,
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

#[derive(Clone, Debug, Eq, PartialEq)]
pub(super) struct Report {
    reference: Ref,
    index: u32,
    sign: Polarity,
    digest: [u8; 32],
    interval: galadril_ontology::knowledge::Interval,
}

struct Accepted {
    links: Vec<Ref>,
    report: Option<Report>,
}

pub(super) struct Session<'a> {
    pub history: &'a std::cell::RefCell<Vec<Revision>>,
    pub model: &'a Model,
    pub case: usize,
    pub cut: u64,
    pub model_version: u64,
    pub recorded: i64,
    pub deployment: u8,
    pub foreign: bool,
}

impl Host for Session<'_> {
    fn check(
        &self,
        manifest: &Manifest,
        _: &Ref,
        row: &Instance,
        _: Option<&[Target]>,
    ) -> Result<()> {
        if manifest.context.cut != self.cut ||
            row.definition.sha256 != self.model.digest() ||
            manifest.pin.generation != format!("{:032x}", self.deployment)
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn resolve(
        &self,
        manifest: &Manifest,
        link: &InstanceReference,
    ) -> Result<Target> {
        let (name, kind, n, revision) = match link.member.as_str() {
            "origin" if link.instance_id == id(5)? => {
                ("Source", Kind::Source, 5, u64::from(self.deployment))
            },
            "origin" => ("Source", Kind::Source, 1, self.cut),
            "capture" => ("Activity", Kind::Activity, 15, self.cut),
            "subject" | "buyer" => {
                ("Entity", Kind::Entity, 11, u64::from(self.deployment))
            },
            "seller" if link.instance_id == id(12)? => {
                ("Entity", Kind::Entity, 12, 1)
            },
            "seller" => ("Entity", Kind::Entity, 13, 1),
            "target" => ("Entity", Kind::Entity, 19, 1),
            "occurrence" => ("Event", Kind::Event, 14, 1),
            "conclusion" => ("Assertion", Kind::Assertion, 17, self.cut),
            "derivation" => ("Activity", Kind::Activity, 18, self.cut),
            "premises" if link.instance_id == id(32)? => {
                ("Evidence", Kind::Evidence, 32, self.cut)
            },
            "premises" if link.instance_id == id(33)? => {
                let revision =
                    if self.deployment == 2 || self.model_version == 2 {
                        self.cut
                    } else {
                        1
                    };
                ("Evidence", Kind::Evidence, 33, revision)
            },
            _ => return Err(Error::InvalidTuple),
        };
        let mut pin = manifest.pin.clone();
        pin.symbol = name.into();
        pin.kind = "entity".into();
        let address = if self.foreign {
            Ref::new("tenant", "neighbor", kind, &id(n)?, "1")?
        } else {
            item(kind, n, revision)?
        };
        Ok(Target { address, pin })
    }
}

fn id(n: u32) -> Result<String> {
    Ok(item(Kind::Entity, n, 1)?.key().to_owned())
}

impl Session<'_> {
    fn ingest(
        &self,
        actor: Publisher,
        address: &Ref,
        symbol: &str,
        body: Value,
    ) -> Result<Accepted> {
        let relation = address.kind() == Kind::Relation;
        let pin = DefinitionPin {
            ontology_id: "eskg.canonical".into(),
            module_version: "1.0.0".into(),
            source_revision: format!("source_{}", self.deployment),
            generation: format!("{:032x}", self.deployment),
            sha256: self.model.digest().into(),
            symbol: symbol.into(),
            kind: if relation { "relation" } else { "entity" }.into(),
        };
        let manifest = Manifest {
            definition: Ref::new(
                "tenant",
                "fixture",
                Kind::Definition,
                symbol,
                &pin.generation,
            )?,
            model: ModuleVersion::new(
                "fixture.measure".parse().map_err(|_| Error::InvalidKey)?,
                Version::new(self.model_version, 0, 0),
            )
            .reference("Study".parse().map_err(|_| Error::InvalidKey)?),
            context: BindingContext {
                tenant: Key::new("tenant")?,
                scope: Key::new("private")?,
                cut: self.cut,
                minimum_profile: Key::new("fixture")?,
            },
            workspace: Key::new("study")?,
            installation: Key::new("fixture")?,
            pin: pin.clone(),
        };
        let mut row = Instance {
            definition: pin,
            tenant_id: "tenant".into(),
            workspace_id: "study".into(),
            installation_id: "fixture".into(),
            instance_id: address.key().into(),
            revision: address
                .revision()
                .parse()
                .map_err(|_| Error::InvalidTuple)?,
            actor_id: actor.principal().into(),
            state: "active".into(),
            body: serde_json::from_value(body)
                .map_err(|_| Error::InvalidTuple)?,
        };
        row.body
            .fields
            .insert("objectId".into(), json!(address.key()));
        let bytes = serde_json::to_vec(&(&manifest.model, &row))
            .map_err(|_| Error::InvalidTuple)?;
        let signature = actor.sign(self.case, self.cut, &bytes)?;
        let expected = match address.kind() {
            Kind::Hypothesis => Publisher::Linkage,
            Kind::DerivedKnowledge => Publisher::Amarth,
            Kind::Observation | Kind::Assertion | Kind::Relation => {
                Publisher::Vision
            },
            _ => return Err(Error::InvalidTuple),
        };
        expected.verify(self.case, self.cut, &bytes, &signature)?;
        let checked = self.model.admit(&manifest, address, &row, self)?;
        let report = if address.kind() == Kind::Assertion {
            let text = |name: &str| {
                checked
                    .instance()
                    .body
                    .fields
                    .get(name)
                    .and_then(Value::as_str)
                    .ok_or(Error::InvalidTuple)
            };
            let index = self.history.borrow().len() + 1;
            let record_time = self.recorded;
            let replaces = if self.cut == 1 ||
                self.model_version == 2 ||
                address.key() == id(32)?
            {
                None
            } else if address.key() == id(4)? {
                Some("2")
            } else {
                Some("1")
            };
            let wire = serde_json::from_value(json!({"fields":{
                "modelModule":"fixture.measure","modelName":"Study","modelVersion":format!("{}.0.0",self.model_version),
                "statementId": text("statementId")?, "revision":index.to_string(), "replaces":replaces,
                "basis":"Assertion","attitude":text("attitude")?, "startMicros":text("startMicros")?,
                "endMicros":text("endMicros")?, "producedMicros":record_time.to_string(),"recordedMicros":record_time.to_string()
            }})).map_err(|_|Error::InvalidTuple)?;
            let contribution =
                Revision::decode(&wire).map_err(|_| Error::InvalidTuple)?;
            checked.check_contribution(&contribution)?;
            let sign = match contribution.assertion().attitude() {
                Attitude::Support => Polarity::Support,
                Attitude::Refute => Polarity::Refute,
                _ => return Err(Error::InvalidTuple),
            };
            let report = Report {
                reference: address.clone(),
                index: contribution.index().get(),
                sign,
                interval: contribution.assertion().validity(),
                digest: Sha256::digest(&bytes).into(),
            };
            self.history.borrow_mut().push(contribution);
            Some(report)
        } else {
            None
        };
        let links = checked
            .links()
            .iter()
            .map(|(_, target)| target.clone())
            .collect();
        Ok(Accepted { links, report })
    }

    pub fn vision(
        &self,
        observed: i64,
        recorded: i64,
        known: i64,
        end: i64,
        positive: bool,
        partial: bool,
    ) -> Result<Report> {
        let links = self.ingest(Publisher::Vision,&item(Kind::Observation,2,self.cut)?,"Observation",json!({
            "fields":{"origin": id(1)?, "capture":id(15)?, "subject":id(11)?,
            "payload":format!("sample-{}",self.cut),"observedMicros":observed.to_string(),
            "producedMicros":recorded.to_string(),"recordedMicros":recorded.to_string(),
            "knownMicros":known.to_string()}}))?;
        assert!(links.links.contains(&item(Kind::Source, 1, self.cut)?));
        assert!(links.links.contains(&item(Kind::Activity, 15, self.cut)?));
        let primary = if partial {
            self.ingest(Publisher::Vision,&item(Kind::Assertion,31,1)?,"Assertion",json!({
                "fields":{"statementId":"1","proposition":"reported-outcome","attitude":"Support",
                "startMicros":"0","endMicros":"5"}}))?;
            item(Kind::Assertion, 32, 1)?
        } else {
            item(Kind::Assertion, 3, self.cut)?
        };
        self.ingest(Publisher::Vision,&primary,"Assertion",json!({
            "fields":{"statementId":"1","proposition":"reported-outcome","attitude": if positive {"Support"} else {"Refute"},
            "startMicros":if partial {"5"} else {"0"},"endMicros":end.to_string()}}))?.report.ok_or(Error::InvalidTuple)
    }

    pub fn relation(&self) -> Result<()> {
        let links = self.ingest(Publisher::Vision,&item(Kind::Relation,10,self.cut)?,"Relation",json!({
            "fields":{"priceMinor":"9007199254740993","currency":"EUR"},
            "roles":{"buyer":[id(11)?],"seller":[id(12)?,id(13)?],"target":[id(19)?],"occurrence":[id(14)?]}
        }))?;
        let links = links.links;
        assert_eq!(links.len(), 5);
        assert!(
            links.contains(&item(Kind::Entity, 12, 1)?) &&
                links.contains(&item(Kind::Entity, 13, 1)?)
        );
        Ok(())
    }

    pub fn linkage(&self, action: &str, masses: [u32; 2]) -> Result<[u8; 32]> {
        if masses.contains(&0) ||
            masses.iter().copied().map(u64::from).sum::<u64>() != 10_000
        {
            return Err(Error::InvalidTuple);
        }
        let pair = json!({"observation":id(2)?,"revision":self.cut,"model":self.model_version,
            "proposal":action,"alternatives":[id(12)?,id(13)?],"basis_points":masses});
        let bytes =
            serde_json::to_vec(&pair).map_err(|_| Error::InvalidTuple)?;
        let signed = Publisher::Linkage.sign(self.case, self.cut, &bytes)?;
        Publisher::Linkage.verify(self.case, self.cut, &bytes, &signed)?;
        let handle = format!("{:x}", Sha256::digest(&bytes));
        for (hypothesis, candidate) in [(7, 12), (8, 13)] {
            self.ingest(Publisher::Linkage,&item(Kind::Hypothesis,hypothesis,self.cut)?,"Hypothesis", json!({
                "fields":{"statementId":hypothesis.to_string(),"proposition":format!("candidate-{candidate}"),
                "protocol":action,"candidates":handle,"startMicros":"0","endMicros":"10"}
            }))?;
        }
        Ok(Sha256::digest(&bytes).into())
    }

    pub fn withdraw(&self) -> Result<()> {
        let body = serde_json::from_value(json!({"fields":{
            "modelModule":"fixture.measure","modelName":"Study","modelVersion":"1.0.0",
            "statementId":"1", "revision":"3", "replaces":"1", "basis":"Retraction",
            "attitude":"Withdraw","startMicros":"0","endMicros":"10",
            "producedMicros":self.recorded.to_string(),"recordedMicros":self.recorded.to_string()
        }})).map_err(|_|Error::InvalidTuple)?;
        let revision =
            Revision::decode(&body).map_err(|_| Error::InvalidTuple)?;
        self.history.borrow_mut().push(revision);
        Ok(())
    }

    fn replay(&self, records: &[Report]) -> Result<()> {
        let rows = self.history.borrow();
        let first = rows.first().ok_or(Error::Unavailable)?;
        let mut history = History::new(first.statement().clone());
        for revision in rows.iter() {
            assert_eq!(revision.statement(), history.statement());
            assert_eq!(
                history
                    .append(revision.assertion())
                    .map_err(|_| Error::Conflict)?,
                revision.index()
            );
        }
        let view = history
            .snapshot(RecordedAt(self.recorded), |_, _| Ok(()))
            .map_err(|_| Error::Denied)?;
        let assessment = view.assessment(ValidAt(7));
        for (sign, expected) in [
            (Polarity::Support, assessment.supports()),
            (Polarity::Refute, assessment.refutations()),
        ] {
            let mut active = records
                .iter()
                .filter(|row| {
                    row.sign == sign && row.interval.contains(ValidAt(7))
                })
                .map(|row| row.index)
                .collect::<Vec<_>>();
            active.sort_unstable();
            assert_eq!(active, expected);
        }
        Ok(())
    }

    pub fn amarth(
        &self,
        records: &[Report],
        candidates: Option<[u8; 32]>,
        revised: bool,
    ) -> Result<(Option<Vec<Ref>>, crate::Generation)> {
        self.replay(records)?;
        let facts: std::collections::BTreeSet<_> = records
            .iter()
            .filter(|r| r.interval.contains(ValidAt(7)))
            .map(|r| r.sign)
            .collect();
        let mut witness = Sha256::new();
        witness.update(seed(self.case, self.cut)?);
        witness.update(7_i64.to_be_bytes());
        if let Some(distribution) = candidates {
            witness.update(distribution);
        }
        for record in records {
            witness.update(record.digest);
        }
        let program =
            Program::compile(if revised { REVISED } else { ORIGINAL })
                .map_err(|_| Error::InvalidTuple)?;
        let scope = Scope::new(
            [1; 32],
            program.digest().map_err(|_| Error::InvalidTuple)?,
            self.cut,
        )
        .map_err(|_| Error::Scope)?;
        let reports = facts
            .iter()
            .map(|sign| {
                program
                    .atom("Report", &["Endpoint"], *sign)
                    .map_err(|_| Error::InvalidTuple)
            })
            .collect::<Result<Vec<_>>>()?;
        let snapshot = program
            .snapshot(scope, &reports)
            .map_err(|_| Error::InvalidTuple)?;
        let raw = Reference
            .derive(&snapshot)
            .map_err(|_| Error::Unavailable)?;
        let model = deduction::verify(&snapshot, &raw)
            .map_err(|_| Error::InvalidTuple)?;
        let inputs: [u8; 32] = witness.finalize().into();
        let collection = seed(self.case, 0)?;
        let archive = self.model.pin().0;
        let pin =
            Pin::new(collection, archive, inputs).map_err(|_| Error::Scope)?;
        assert_eq!(pin.archive(), &self.model.pin().0);
        assert_eq!(pin.collection(), &seed(self.case, 0)?);
        assert_eq!(pin.inputs(), &inputs);
        let proof = certification::encode(pin, &model)
            .map_err(|_| Error::InvalidTuple)?;
        let signature = Publisher::Amarth.sign(self.case, self.cut, &proof)?;
        Publisher::Amarth.verify(self.case, self.cut, &proof, &signature)?;
        let replay = certification::verify(pin, &snapshot, &proof)
            .map_err(|_| Error::InvalidTuple)?;
        let swapped =
            Pin::new(archive, inputs, collection).map_err(|_| Error::Scope)?;
        assert!(certification::verify(swapped, &snapshot, &proof).is_err());
        assert!(certification::verify(pin, &snapshot, &[]).is_err());
        let target = program
            .atom("Disagreement", &["Endpoint"], Polarity::Support)
            .map_err(|_| Error::InvalidTuple)?;
        let claims = records
            .iter()
            .filter(|row| row.interval.contains(ValidAt(7)))
            .map(|row| {
                let atom = program
                    .atom("Report", &["Endpoint"], row.sign)
                    .map_err(|_| Error::InvalidTuple)?;
                Ok((row.reference.clone(), atom))
            })
            .collect::<Result<std::collections::BTreeMap<_, _>>>()?;
        let present = replay.contains(target);
        let generation = crate::Generation {
            program,
            cut: eskg_gol::maintenance::Cut {
                tenant: Key::new("tenant")?,
                domain: Key::new(&format!("workflow-{}", self.case))?,
                tenant_pin: [1; 32],
                pin,
                revision: self.cut,
                claims,
                proofs: Vec::new(),
            },
            goal: target,
            present,
        };
        if !present {
            return Ok((None, generation));
        }
        let admitted = self.ingest(Publisher::Amarth,&item(Kind::DerivedKnowledge,9,self.cut)?,"DerivedKnowledge",json!({
            "fields":{"conclusion":id(17)?,"derivation":id(18)?,"premises":[id(32)?,id(33)?],
            "ruleRevision":if revised {"v2"} else {"v1"},"supportManifest":format!("{:x}",Sha256::digest(&proof))}
        }))?;
        let contrary = if self.deployment == 2 || self.model_version == 2 {
            self.cut
        } else {
            1
        };
        let premises = admitted
            .links
            .iter()
            .filter(|target| target.kind() == Kind::Evidence)
            .cloned()
            .collect::<Vec<_>>();
        assert_eq!(
            premises,
            vec![
                item(Kind::Evidence, 32, self.cut)?,
                item(Kind::Evidence, 33, contrary)?,
            ]
        );
        Ok((Some(premises), generation))
    }
}

const ORIGINAL: &str = "
    domain Measure = Endpoint;
    input Report(Measure);
    output Disagreement(Measure);
    rule compare: Disagreement(?x) :- Report(?x), !Report(?x);
";

const REVISED: &str = "
    domain Measure = Endpoint;
    input Report(Measure);
    output Positive(Measure);
    output Disagreement(Measure);
    rule observe: Positive(?x) :- Report(?x);
    rule compare: Disagreement(?x) :- Positive(?x), !Report(?x);
";

impl Session<'_> {
    pub fn contrary(&self, known: i64) -> Result<Report> {
        self.ingest(Publisher::Vision,&item(Kind::Observation,6,self.cut)?,"Observation",json!({
            "fields":{"origin": id(5)?, "capture":id(15)?, "subject":id(11)?,
            "payload":"independent-sample","observedMicros":"2","producedMicros":"8",
            "recordedMicros":self.recorded.to_string(),"knownMicros":known.to_string()}}))?;
        self.ingest(Publisher::Vision,&item(Kind::Assertion,4,self.cut)?,"Assertion",json!({
            "fields":{"statementId":"1","proposition":"reported-outcome","attitude":"Refute",
            "startMicros":"0","endMicros":"10"}}))?.report.ok_or(Error::InvalidTuple)
    }
}
