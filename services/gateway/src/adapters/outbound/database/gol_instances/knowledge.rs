//! Private publication on a dedicated RLS connection. An independent shared
//! head lock prevents instance updates between admission and activation.
use std::time::{Duration, Instant};

use anyhow::{Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use eskg_core::Key;
use eskg_postgres::{
    Action, Authority, Candidate, Canonical, Command, Guard, Head,
    Maintenance, PgCurrentWrite, PgJournal, Refused, Rights, Scope, Stage,
    State, transact,
};
use sqlx::PgConnection;
use sqlx::types::Json;

use super::super::connection::Database;
use super::scoped_transaction;
use crate::application::ports::instances::{
    CommitGuard, Projection, ProjectionRecovery,
};

fn key(value: &str) -> Result<Key, Refused> {
    Key::new(value).map_err(|_| Refused)
}

fn command(input: &Projection<'_>) -> Result<Command> {
    let state = &input.state;
    let scope = input.scope;
    ensure!(
        scope.tenant_id == state.tenant() &&
            scope.owner_id == input.current.actor_id &&
            scope.workspace_id == input.current.workspace_id &&
            scope.installation_id == input.current.installation_id &&
            scope.tenant_id == input.current.tenant_id,
        "Knowledge namespace mismatch"
    );
    let position = i64::try_from(state.revision())?;
    let request = key(&position.to_string())?;
    Ok(Command {
        scope: Scope {
            tenant: key(state.tenant())?,
            domain: key(state.domain())?,
            principal: key(input.principal)?,
            owner: key(&scope.owner_id)?,
            installation: key(&scope.installation_id)?,
            workspace: key(&scope.workspace_id)?,
            workload: key("gateway.instances.knowledge")?,
            grant: key(&URL_SAFE_NO_PAD.encode(input.authority))?,
            collection: key(&scope.capability_id)?,
            purpose: key(input.channel.1)?,
            destination: key(input.channel.0)?,
            operation: key("certify.v2")?,
        },
        business: request.clone(),
        request,
        expected: Head {
            position: position.checked_sub(1).ok_or(Refused)?,
            digest: input.predecessor,
        },
        fence: 1,
        definition: state.definition(),
        authority: input.authority,
        cut: state.commitment(),
        payload: Canonical::checked(
            state.manifest().to_vec(),
            Canonical::digest(state.manifest()),
        )?,
    })
}

/// A live decision retained only for this exact private transaction. The
/// journal checks the durable epoch under its own row lock. An epoch change
/// freezes the component until its owner reconciles it.
struct Permit<'a> {
    command: &'a Command,
    action: Action<'a>,
    expected: Option<[u8; 32]>,
    start: Instant,
}

impl Authority for Permit<'_> {
    type Permit<'a>
        = &'a Self
    where
        Self: 'a;

    fn admit<'a>(
        &'a self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<&'a Self, Refused> {
        if self.matches(command, action) {
            Ok(self)
        } else {
            Err(Refused)
        }
    }
}

impl Permit<'_> {
    fn matches(&self, command: &Command, action: Action<'_>) -> bool {
        std::ptr::eq(self.command, command) &&
            self.start.elapsed() < Duration::from_secs(5) &&
            match (self.action, action) {
                (Action::Activate(expected), Action::Activate(actual)) => {
                    std::ptr::eq(expected, actual)
                },
                (
                    Action::ReadCurrent(expected),
                    Action::ReadCurrent(actual),
                ) => expected == actual,
                (Action::Record, Action::Record) |
                (Action::Read, Action::Read) => true,
                _ => false,
            }
    }
}

impl Guard for &Permit<'_> {
    fn check(
        &self,
        _rights: Rights,
        stage: Stage,
        command: &Command,
        action: Action<'_>,
        observed: Option<&State>,
    ) -> bool {
        if !self.matches(command, action) {
            return false;
        }
        match (self.expected, observed) {
            (Some(expected), Some(State::Active(receipt))) => {
                receipt.head.digest == expected
            },
            (Some(_), _) => stage == Stage::Locked && observed.is_none(),
            (None, _) => true,
        }
    }
}

/// A proof recovery can never progress to activation. Only a fresh
/// computation can own an unpublished obligation.
enum Step {
    Record,
    Activate(Candidate),
    Current(Head),
    Predecessor([u8; 32]),
}

/// Keep the verified cut alive for every journal checkpoint. The journal
/// future owns no borrowed access to the caller's GOL authority or SQL lock.
struct Publication {
    command: Command,
    intent: Canonical,
    state: std::sync::Arc<eskg_gol::maintenance::State>,
    step: Step,
    start: Instant,
}

impl Publication {
    fn permit(&self) -> Permit<'_> {
        let (action, expected) = match &self.step {
            Step::Record => (Action::Record, None),
            Step::Activate(value) => (Action::Activate(value), None),
            Step::Current(head) => {
                (Action::ReadCurrent(*head), Some(head.digest))
            },
            Step::Predecessor(digest) => (Action::Read, Some(*digest)),
        };
        Permit {
            command: &self.command,
            action,
            expected,
            start: self.start,
        }
    }

    async fn apply(
        &mut self,
        conn: &mut PgConnection,
        access: &dyn CommitGuard,
        current: &galadril_ontology::instance::Instance,
    ) -> Result<State> {
        access.recheck(Some(current)).await?;
        self.start = Instant::now();
        let action = self.permit().action;
        let state = match action {
            Action::Record | Action::Activate(_) => {
                transact(
                    &mut PgCurrentWrite(conn),
                    self,
                    &self.command,
                    action,
                )
                .await?
            },
            Action::Read | Action::ReadCurrent(_) => {
                transact(&mut PgJournal(conn), self, &self.command, action)
                    .await?
            },
        };
        Ok(state)
    }

    async fn confirm(
        &mut self,
        conn: &mut PgConnection,
        access: &dyn CommitGuard,
        current: &galadril_ontology::instance::Instance,
    ) -> Result<[u8; 32]> {
        match self.apply(conn, access, current).await? {
            State::Active(receipt) => return Ok(receipt.head.digest),
            State::Recorded(_) => {
                ensure!(
                    matches!(self.step, Step::Record),
                    "Unpublished history"
                )
            },
        }
        let produced = sqlx::query_scalar(
            "SELECT (EXTRACT(EPOCH FROM clock_timestamp())*1000000)::bigint",
        )
        .fetch_one(&mut *conn)
        .await?;
        self.step = Step::Activate(Candidate::from_maintenance(
            &self.command,
            &self.state,
            produced,
            self.intent.clone(),
        )?);
        let State::Active(receipt) = self.apply(conn, access, current).await?
        else {
            anyhow::bail!("Incomplete publication")
        };
        Ok(receipt.head.digest)
    }
}

impl Authority for Publication {
    type Permit<'a> = &'a Self;

    fn admit(
        &self,
        command: &Command,
        action: Action<'_>,
    ) -> Result<&Self, Refused> {
        let permit = self.permit();
        let authority = Maintenance::new(&permit, &self.state, &self.intent);
        authority.admit(command, action)?;
        Ok(self)
    }
}

impl Guard for &Publication {
    fn check(
        &self,
        rights: Rights,
        stage: Stage,
        command: &Command,
        action: Action<'_>,
        observed: Option<&State>,
    ) -> bool {
        let permit = self.permit();
        let authority = Maintenance::new(&permit, &self.state, &self.intent);
        authority.admit(command, action).is_ok_and(|guard| {
            guard.check(rights, stage, command, action, observed)
        })
    }
}

pub(super) async fn publish(
    database: &Database,
    projection: Projection<'_>,
    access: &dyn CommitGuard,
) -> Result<[u8; 32]> {
    let command = command(&projection)?;
    let bytes = serde_json::to_vec(&(
        "gateway.knowledge.v2",
        command.authority,
        command.cut,
    ))?;
    let digest = Canonical::digest(&bytes);
    let intent = Canonical::checked(bytes, digest)?;
    let mut lock = scoped_transaction(database, projection.scope).await?;
    let Json(head):Json<galadril_ontology::instance::Instance>=sqlx::query_scalar(
        "SELECT payload FROM gol_instance_heads h JOIN gol_instance_revisions r
         USING (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,revision)
         WHERE instance_id=$1 AND h.active FOR SHARE OF h"
    ).bind(&projection.current.instance_id).fetch_one(&mut *lock).await?;
    ensure!(&head == projection.current, "Stale knowledge head");
    let step = match projection.recover {
        None => Step::Record,
        Some(ProjectionRecovery::Current(digest)) => Step::Current(Head {
            position: i64::try_from(projection.state.revision())?,
            digest,
        }),
        Some(ProjectionRecovery::Predecessor(digest)) => {
            Step::Predecessor(digest)
        },
    };
    let mut write = Publication {
        command,
        intent,
        state: projection.state,
        step,
        start: Instant::now(),
    };
    let mut conn = database.journal_session().await?;
    let anchor = write.confirm(&mut conn, access, projection.current).await?;
    lock.commit().await?;
    Ok(anchor)
}
