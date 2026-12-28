//! Private publication on a dedicated RLS connection. An independent shared
//! head lock prevents instance updates between admission and activation.
use std::time::{Duration, Instant};

use anyhow::{Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use eskg_core::Key;
use eskg_postgres::{
    Action, Authority, Candidate, Canonical, Command, Guard, Head,
    Maintenance, PgJournal, Refused, Rights, Scope, Stage, State, transact,
};
use sqlx::PgConnection;
use sqlx::types::Json;

use super::super::connection::Database;
use super::scoped_transaction;
use crate::application::ports::instances::{CommitGuard, Projection};

fn key(value: &str) -> Result<Key, Refused> {
    Key::new(value).map_err(|_| Refused)
}

fn command(input: &Projection<'_>) -> Result<Command> {
    let state = input.state;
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

// Erase the concrete GAT permit inside its lifetime. Only this bounded
// transaction future crosses the async InstanceStore boundary.
fn admitted<'a>(
    store: &'a mut PgJournal<'a>,
    authority: &'a Maintenance<'a, Permit<'a>>,
    command: &'a Command,
    action: Action<'a>,
) -> std::pin::Pin<Box<dyn Future<Output = Result<State, Refused>> + Send + 'a>>
{
    Box::pin(transact(store, authority, command, action))
}

struct Write<'a> {
    projection: Projection<'a>,
    access: &'a dyn CommitGuard,
    command: Command,
    intent: Canonical,
}

impl Write<'_> {
    async fn apply(
        &self,
        conn: &mut PgConnection,
        action: Action<'_>,
    ) -> Result<State> {
        self.access.recheck(Some(self.projection.current)).await?;
        let permit = Permit {
            command: &self.command,
            action,
            expected: self.projection.recover,
            start: Instant::now(),
        };
        let authority =
            Maintenance::new(&permit, self.projection.state, &self.intent);
        Ok(
            admitted(&mut PgJournal(conn), &authority, &self.command, action)
                .await?,
        )
    }

    async fn confirm(&self, conn: &mut PgConnection) -> Result<[u8; 32]> {
        let action = if self.projection.recover.is_some() {
            Action::Read
        } else {
            Action::Record
        };
        let active = match self.apply(conn, action).await? {
            State::Active(receipt) => receipt,
            State::Recorded(_) => {
                let produced = sqlx::query_scalar(
                    "SELECT (EXTRACT(EPOCH FROM clock_timestamp())*1000000)::bigint",
                )
                .fetch_one(&mut *conn)
                .await?;
                let candidate = Candidate::from_maintenance(
                    &self.command,
                    self.projection.state,
                    produced,
                    self.intent.clone(),
                )?;
                let State::Active(receipt) =
                    self.apply(conn, Action::Activate(&candidate)).await?
                else {
                    anyhow::bail!("Incomplete publication")
                };
                receipt
            },
        };
        Ok(active.head.digest)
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
    let write = Write {
        projection,
        access,
        command,
        intent,
    };
    let mut conn = database.journal_session().await?;
    let anchor = write.confirm(&mut conn).await?;
    lock.commit().await?;
    Ok(anchor)
}
