//! Bind GOL's authorized answer to an independently recoverable ESKG
//! component. A fresh calculation starts its own chain, even at a later
//! instance revision.
use std::collections::BTreeMap;
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use eskg_core::{Dependency, DependencyRole, Justification, Key, Kind, Ref};
use eskg_gol::maintenance::{Cut, State};
use galadril_ontology::certification::{self, Pin};
use galadril_ontology::instance::Instance;
use serde::{Deserialize, Serialize};

use super::custody::{Receipt, hash};
use super::live::Live;
use super::solve::{self, Admission, Gate};
use crate::application::ports::instances::{
    CommitGuard, Origin, Projection, ProjectionRecovery,
};

type Digest = [u8; 32];

/// Only the authenticated private proof envelope can supply a prior anchor.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Checkpoint {
    predecessor: Digest,
    anchor: Digest,
    certificate: String,
}

struct Session<'a> {
    live: &'a Live<'a>,
    input: &'a Admission,
    current: &'a Instance,
    authority: Digest,
    domain: String,
}

#[async_trait::async_trait]
impl CommitGuard for Session<'_> {
    async fn recheck(&self, current: Option<&Instance>) -> Result<()> {
        ensure!(current == Some(self.current), "Changed knowledge head");
        self.live.recheck(self.input).await
    }
}

pub(super) fn checked<T>(value: Result<T, eskg_core::Error>) -> Result<T> {
    value.map_err(|_| anyhow::anyhow!("Knowledge projection refused"))
}

pub(super) fn occurrences(
    cut: &mut Cut,
    row: &Instance,
    program: &galadril_ontology::rules::Program,
    origin: &Origin,
) -> Result<()> {
    let revision = row.revision.to_string();
    let issuer = URL_SAFE_NO_PAD.encode(cut.pin.collection());
    let reference = |kind, key: &str| {
        checked(Ref::new(&row.tenant_id, &issuer, kind, key, &revision))
    };
    let source = reference(Kind::Source, &row.instance_id)?;
    let agent = reference(Kind::Agent, &origin.writer)?;
    for (index, atom) in solve::inputs(row, program)?.into_iter().enumerate() {
        let key = index.to_string();
        let observation = reference(Kind::Observation, &key)?;
        let claim = reference(Kind::Assertion, &key)?;
        cut.proofs.push(checked(Justification::new(
            reference(Kind::Evidence, &format!("capture/{key}"))?,
            observation.clone(),
            reference(Kind::Activity, &origin.request)?,
            vec![
                checked(Dependency::new(
                    DependencyRole::Source,
                    source.clone(),
                ))?,
                checked(Dependency::new(
                    DependencyRole::Agent,
                    agent.clone(),
                ))?,
            ],
        ))?);
        cut.proofs.push(checked(Justification::new(
            reference(Kind::Evidence, &format!("input/{key}"))?,
            claim.clone(),
            reference(Kind::Activity, "program-input")?,
            vec![checked(Dependency::new(
                DependencyRole::Observation,
                observation,
            ))?],
        ))?);
        cut.claims.insert(claim, atom);
    }
    Ok(())
}

impl Session<'_> {
    async fn cut(&self, row: &Instance, position: u64) -> Result<Cut> {
        let mut cut = Cut {
            tenant: checked(Key::new(&row.tenant_id))?,
            domain: checked(Key::new(&self.domain))?,
            tenant_pin: hash(
                b"galadril.knowledge.tenant.v1\0",
                &row.tenant_id,
            )?,
            pin: Pin::new(
                self.live.history.selector.collection,
                self.input.archive,
                hash(b"galadril.knowledge.revision.v1\0", row)?,
            )?,
            revision: position,
            claims: BTreeMap::new(),
            proofs: Vec::new(),
        };
        let origin = self.live.store.origin(self.live.scope, row).await?;
        occurrences(&mut cut, row, &self.input.program, &origin)?;
        Ok(cut)
    }

    async fn commit(
        &self,
        state: &Arc<State>,
        predecessor: Digest,
        recover: Option<ProjectionRecovery>,
    ) -> Result<Digest> {
        let projection = Projection {
            state: Arc::clone(state),
            predecessor,
            recover,
            authority: self.authority,
            scope: self.live.scope,
            principal: self.live.actor.user,
            channel: self.live.audience.channel(),
            current: self.current,
        };
        self.live.store.publish_knowledge(projection, self).await
    }

    async fn prior(
        &self,
        row: &Instance,
        position: u64,
        seal: &Checkpoint,
    ) -> Result<Arc<State>> {
        let cut = self.cut(row, position).await?;
        let state = Arc::new(checked(State::recover(
            &self.input.program,
            cut,
            &URL_SAFE_NO_PAD.decode(&seal.certificate)?,
        ))?);
        let recovery = if row == self.current {
            ProjectionRecovery::Current(seal.anchor)
        } else {
            ensure!(
                row.revision.checked_add(1) == Some(self.current.revision),
                "Missing immediate predecessor"
            );
            ProjectionRecovery::Predecessor(seal.anchor)
        };
        let actual = self
            .commit(&state, seal.predecessor, Some(recovery))
            .await?;
        ensure!(actual == seal.anchor, "Wrong custody");
        Ok(state)
    }

    fn verify(&self, state: &State, receipt: &Receipt) -> Result<()> {
        let snapshot = solve::snapshot(self.current, &self.input.program)?;
        let pin = Pin::new(
            self.live.history.selector.collection,
            self.input.archive,
            hash(b"galadril.knowledge.revision.v1\0", self.current)?,
        )?;
        let reference =
            certification::verify(pin, &snapshot, &receipt.bytes()?)?;
        ensure!(
            state.model().atoms() == reference.atoms() &&
                state.model().supports() == reference.supports(),
            "Inconsistent certified knowledge"
        );
        Ok(())
    }
}

pub(super) async fn publish(
    live: &Live<'_>,
    input: &Admission,
    receipt: &mut Receipt,
) -> Result<()> {
    let history = live.history;
    let (current, earlier) =
        history.rows.split_last().context("Missing head")?;
    let first = history.rows.first().context("Missing anchor")?;
    let authority = hash(
        b"galadril.eskg.authority.v2\0",
        &(history.selector, input.archive, &input.flow),
    )?;
    let domain = URL_SAFE_NO_PAD.encode(hash(
        b"galadril.eskg.domain.v2\0",
        &(authority, first.revision),
    )?);
    let session = Session {
        live,
        input,
        current,
        authority,
        domain,
    };
    let position = u64::try_from(history.rows.len())?;
    let (state, predecessor) = if let Some(previous) = &history.previous {
        let seal = previous
            .checkpoint
            .as_ref()
            .context("Missing ESKG checkpoint")?;
        if previous.last == current.revision {
            let state = session.prior(current, position, seal).await?;
            return session.verify(&state, receipt);
        }
        let prior = earlier.last().context("Missing predecessor")?;
        let old = session
            .prior(prior, u64::try_from(earlier.len())?, seal)
            .await?;
        let delta = checked(
            old.advance(&input.program, session.cut(current, position).await?),
        )?;
        (delta.next, seal.anchor)
    } else {
        (
            checked(State::rebuild(
                &input.program,
                session.cut(current, position).await?,
            ))?,
            [0; 32],
        )
    };
    let state = Arc::new(state);
    session.verify(&state, receipt)?;
    let anchor = session.commit(&state, predecessor, None).await?;
    receipt.checkpoint = Some(Checkpoint {
        predecessor,
        anchor,
        certificate: URL_SAFE_NO_PAD.encode(state.certificate()),
    });
    Ok(())
}
