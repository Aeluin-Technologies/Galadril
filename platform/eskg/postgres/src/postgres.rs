//! SQLx adapter over one cancellation-bounded, domain-local transaction.

use sqlx::{Connection, PgConnection, Row};

use crate::binding::recording;
use crate::{
    Action, Admitted, Canonical, Command, Commitment, Guard, Head, PgEffect,
    Publication, Refused, Stage, State, receipt,
};

/// Borrow a dedicated application connection for a single operation.
/// This adapter never provisions storage or manages an external transaction.
pub struct PgJournal<'a>(pub &'a mut PgConnection);

/// Write a freshly verified cut. An exact write retry can only return
/// the settled frontier. A historical read or an independently pinned
/// current read must use [`PgJournal`] and its own explicit admission.
pub struct PgCurrentWrite<'a>(pub &'a mut PgConnection);

pub(crate) enum Replay {
    Historical,
    Current,
}

impl From<sqlx::Error> for Refused {
    fn from(_: sqlx::Error) -> Self {
        Self
    }
}

/// A settled read cannot coexist with an obligation. An append may
/// recover the exact obligation for the next position.
enum Tail {
    Settled,
    Append,
}

pub(crate) struct Operation<'a, G> {
    pub(crate) admitted: Admitted<'a, G>,
    pub(crate) position: i64,
    pub(crate) digest: Commitment,
}

impl<G: Guard> Operation<'_, G> {
    async fn resolve(
        &self,
        conn: &mut PgConnection,
        envelope: &[u8],
        effect: Option<&impl PgEffect>,
        additional: Option<&Admitted<'_, impl Guard>>,
        replay: Replay,
    ) -> Result<State, Refused> {
        let (command, action) = self.admitted.operation();
        let head =
            lock(conn, command, matches!(action, Action::Record)).await?;
        self.check(Stage::Locked, None)?;
        if let Some(permit) = additional {
            permit.check(Stage::Locked, None)?;
        }
        if let Some(tail) = self.tail(head, replay)? {
            self.require_tail(conn, tail).await?;
        }
        self.lookup(conn, envelope, head, effect).await
    }

    fn tail(
        &self,
        head: Head,
        replay: Replay,
    ) -> Result<Option<Tail>, Refused> {
        let (command, action) = self.admitted.operation();
        match (action, replay) {
            (Action::ReadCurrent(pin), _) if pin != head => {
                return Err(Refused);
            },
            (Action::Record | Action::Activate(_), _)
                if command.expected == head =>
            {
                return Ok(Some(Tail::Append));
            },
            (
                Action::Read | Action::Record | Action::Activate(_),
                Replay::Historical,
            ) => {
                return Ok(None);
            },
            (Action::Read, Replay::Current) => return Err(Refused),
            (Action::ReadCurrent(_), _) |
            (Action::Record | Action::Activate(_), Replay::Current) => {},
        }
        if head.position != self.position ||
            head.position <= 0 ||
            head.digest == [0; 32]
        {
            return Err(Refused);
        }
        Ok(Some(Tail::Settled))
    }

    pub(crate) fn check(
        &self,
        stage: Stage,
        state: Option<&State>,
    ) -> Result<(), Refused> {
        self.admitted.check(stage, state)
    }

    /// The frontier lock serializes writers, but recording an input does
    /// not advance the frontier. A lock waiter needs a fresh statement
    /// snapshot to see any successor committed while it waited.
    async fn require_tail(
        &self,
        conn: &mut PgConnection,
        tail: Tail,
    ) -> Result<(), Refused> {
        let scope = &self.admitted.command.scope;
        let consistent: bool = sqlx::query_scalar(
            "SELECT current_setting('transaction_isolation') = 'read committed'
                AND NOT EXISTS (
                    SELECT 1 FROM eskg.pending
                    WHERE tenant=$1 AND domain_key=$2
                      AND NOT ($4 AND position=$3)
                )
                AND NOT EXISTS (
                    SELECT 1 FROM eskg.journal
                    WHERE tenant=$1 AND domain_key=$2 AND position>$3
                )",
        )
        .bind(scope.tenant.as_str())
        .bind(scope.domain.as_str())
        .bind(self.position)
        .bind(matches!(tail, Tail::Append))
        .fetch_one(conn)
        .await?;
        if !consistent {
            return Err(Refused);
        }
        Ok(())
    }

    async fn lookup(
        &self,
        conn: &mut PgConnection,
        envelope: &[u8],
        head: Head,
        effect: Option<&impl PgEffect>,
    ) -> Result<State, Refused> {
        let c = self.admitted.command;
        let tenant = c.scope.tenant.as_str();
        let domain = c.scope.domain.as_str();
        let actor = Canonical::digest(&c.identity()?);
        let row=sqlx::query(
            "SELECT j.position,j.recorded_at,j.recording,
                    j.envelope=$5 AND j.digest=$6 AND j.business_key=$7 AS exact,
                    p.position IS NOT NULL AS pending
             FROM eskg.journal j LEFT JOIN eskg.pending p USING(tenant,domain_key,position)
             WHERE j.tenant=$1 AND j.domain_key=$2 AND j.actor=$3 AND j.request_key=$4"
        ).bind(tenant).bind(domain).bind(actor.as_slice()).bind(c.request.as_str())
            .bind(envelope).bind(self.digest.as_slice()).bind(c.business.as_str())
            .fetch_optional(&mut *conn).await?;
        let previous = predecessor(conn, c).await?;
        if let Some(row) = row {
            let at: i64 = row.try_get("recorded_at")?;
            if !row.try_get::<bool, _>("exact")? ||
                row.try_get::<&[u8], _>("recording")? !=
                    recording(self.digest, at) ||
                row.try_get::<i64, _>("position")? != self.position ||
                previous.is_some_and(|time| time > at)
            {
                return Err(Refused);
            }
            let pending = row.try_get::<bool, _>("pending")?;
            if !crate::transition::eligible(
                self.position,
                head.position,
                pending,
                effect.is_some(),
                matches!(self.admitted.action, Action::Activate(_)),
            ) {
                return Err(Refused);
            }
            if pending {
                if c.expected.digest != head.digest {
                    return Err(Refused);
                }
                let pending = State::Recorded(at);
                self.check(Stage::Scheduled, Some(&pending))?;
                return match self.admitted.action {
                    Action::Read | Action::ReadCurrent(_) => Err(Refused),
                    Action::Record => Ok(pending),
                    Action::Activate(result) => {
                        if let Some(participant) = effect {
                            participant.stage(conn).await?;
                        }
                        let state =
                            receipt::publish(conn, self, at, result).await?;
                        if let Some(participant) = effect {
                            let State::Active(receipt) = &state else {
                                return Err(Refused);
                            };
                            participant.seal(conn, receipt.head).await?;
                        }
                        Ok(state)
                    },
                };
            }
            if let Some(participant) = effect {
                let Action::ReadCurrent(pinned) = self.admitted.action else {
                    return Err(Refused);
                };
                let state = receipt::recover(conn, self, at).await?;
                participant.verify(conn, pinned).await?;
                return Ok(state);
            }
            return receipt::recover(conn, self, at).await;
        }
        if !matches!(self.admitted.action, Action::Record) ||
            c.expected != head
        {
            return Err(Refused);
        }
        let at = clock(conn).await?;
        if previous.is_some_and(|time| time > at) {
            return Err(Refused);
        }
        sqlx::query("INSERT INTO eskg.journal
            (tenant,domain_key,position,actor,request_key,business_key,envelope,digest,recorded_at,recording)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)")
            .bind(tenant).bind(domain).bind(self.position).bind(actor.as_slice())
            .bind(c.request.as_str()).bind(c.business.as_str()).bind(envelope)
            .bind(self.digest.as_slice()).bind(at).bind(recording(self.digest,at).as_slice()).execute(&mut *conn).await?;
        self.check(Stage::Input, None)?;
        sqlx::query("INSERT INTO eskg.pending VALUES ($1,$2,$3)")
            .bind(tenant)
            .bind(domain)
            .bind(self.position)
            .execute(conn)
            .await?;
        let pending = State::Recorded(at);
        self.check(Stage::Scheduled, Some(&pending))?;
        Ok(pending)
    }
}

pub(crate) async fn clock(conn: &mut PgConnection) -> Result<i64, Refused> {
    Ok(sqlx::query_scalar(
        "SELECT (EXTRACT(EPOCH FROM clock_timestamp())*1000000)::bigint",
    )
    .fetch_one(conn)
    .await?)
}

async fn predecessor(
    conn: &mut PgConnection,
    c: &Command,
) -> Result<Option<i64>, Refused> {
    if c.expected == Head::GENESIS {
        return Ok(None);
    }
    let (prior, _) =
        receipt::load(conn, &c.scope, c.expected.position).await?;
    if prior.head != c.expected {
        return Err(Refused);
    }
    Ok(Some(prior.known_at))
}

async fn lock(
    conn: &mut PgConnection,
    c: &Command,
    create: bool,
) -> Result<Head, Refused> {
    let tenant = c.scope.tenant.as_str();
    let domain = c.scope.domain.as_str();
    let allowed:bool=sqlx::query_scalar(
        "SELECT current_user='galadril_app' AND NOT (rolsuper OR rolbypassrls)
            AND current_setting('fsync')='on' AND current_setting('synchronous_commit')='on'
            AND (SELECT count(*)=7 FROM pg_class WHERE relnamespace='eskg'::regnamespace
              AND relname IN ('frontier','journal','pending','result','posting','activation','outbox')
              AND relrowsecurity AND relforcerowsecurity AND relpersistence='p')
         FROM pg_roles WHERE rolname=current_user"
    ).fetch_one(&mut *conn).await?;
    if !allowed {
        return Err(Refused);
    }
    sqlx::query("SELECT set_config('app.tenant_id',$1,true),set_config('app.eskg_domain',$2,true),
        set_config('statement_timeout','10s',true),set_config('lock_timeout','5s',true),
        set_config('transaction_timeout','20s',true),set_config('search_path','pg_catalog',true)")
        .bind(tenant).bind(domain).execute(&mut *conn).await?;
    if create && c.expected == Head::GENESIS {
        sqlx::query(
            "INSERT INTO eskg.frontier(tenant,domain_key) VALUES($1,$2)
                    ON CONFLICT (tenant,domain_key) DO NOTHING",
        )
        .bind(tenant)
        .bind(domain)
        .execute(&mut *conn)
        .await?;
    }
    let (position, anchor): (i64, Vec<u8>) = sqlx::query_as(
        "SELECT position,anchor FROM eskg.frontier
         WHERE tenant=$1 AND domain_key=$2 AND epoch=$3 FOR UPDATE",
    )
    .bind(tenant)
    .bind(domain)
    .bind(c.fence)
    .fetch_one(&mut *conn)
    .await?;
    let head = Head {
        position,
        digest: anchor.try_into().map_err(|_| Refused)?,
    };
    if position == 0 && head != Head::GENESIS {
        return Err(Refused);
    }
    if position > 0 {
        let intact:bool=sqlx::query_scalar(
            "SELECT EXISTS(SELECT 1 FROM eskg.activation a JOIN eskg.frontier f
             USING(tenant,domain_key,position,anchor,known_at)
             WHERE a.tenant=$1 AND a.domain_key=$2)"
        ).bind(tenant).bind(domain).fetch_one(conn).await?;
        if !intact {
            return Err(Refused);
        }
    }
    Ok(head)
}

impl Publication for PgJournal<'_> {
    async fn commit(
        &mut self,
        admitted: Admitted<'_, impl Guard>,
    ) -> Result<State, Refused> {
        commit(
            self.0,
            admitted,
            None::<&crate::effect::Standalone>,
            Replay::Historical,
        )
        .await
    }
}

impl Publication for PgCurrentWrite<'_> {
    async fn commit(
        &mut self,
        admitted: Admitted<'_, impl Guard>,
    ) -> Result<State, Refused> {
        if !matches!(admitted.action, Action::Record | Action::Activate(_)) {
            return Err(Refused);
        }
        commit(
            self.0,
            admitted,
            None::<&crate::effect::Standalone>,
            Replay::Current,
        )
        .await
    }
}

pub(crate) async fn commit<G: Guard>(
    conn: &mut PgConnection,
    admitted: Admitted<'_, G>,
    effect: Option<&impl PgEffect>,
    replay: Replay,
) -> Result<State, Refused> {
    let command = admitted.command;
    if conn.is_in_transaction() {
        return Err(Refused);
    }
    let envelope = command.envelope()?;
    let operation = Operation {
        admitted,
        position: command.expected.position.checked_add(1).ok_or(Refused)?,
        digest: Canonical::digest(&envelope),
    };
    let mut tx = conn.begin().await?;
    let decision = async {
        let state = operation
            .resolve(
                &mut tx,
                &envelope,
                effect,
                None::<&Admitted<'_, G>>,
                replay,
            )
            .await?;
        operation.check(Stage::Commit, Some(&state))?;
        Ok::<_, Refused>(state)
    }
    .await;
    // SQLx queues rollback on drop. A rejected operation on an idle
    // session would otherwise keep the domain locked for other readers.
    match decision {
        Ok(state) => {
            tx.commit().await?;
            Ok(state)
        },
        Err(reason) => {
            tx.rollback().await?;
            Err(reason)
        },
    }
}

/// A live, single-use grant for an authenticated current read. Bind the
/// operation synchronously so its lifetime includes the entire transaction.
pub struct Current<'a, G> {
    command: &'a Command,
    pinned: Head,
    guard: G,
}

/// Acquire the owner's guard over the exact command and current head.
///
/// # Errors
/// Refuses invalid envelopes and any denial by the owner.
pub fn admit_current<'a, A: crate::Authority>(
    owner: &'a A,
    command: &'a Command,
    pinned: Head,
) -> Result<Current<'a, A::Permit<'a>>, Refused> {
    command.validate()?;
    let guard = owner.admit(command, Action::ReadCurrent(pinned))?;
    Ok(Current {
        command,
        pinned,
        guard,
    })
}

impl<E: PgEffect> crate::PgCoupled<'_, E> {
    /// Resume one already committed local effect. The trusted owner must
    /// authorize the exact callback separately from the journal read.
    /// Both guards live through commit. The callback may only use this
    /// connection for bounded SQL against the participant's locked rows.
    /// It must not issue transport requests or touch the journal or session.
    ///
    /// # Errors
    /// Refuses historical, pending, inconsistent or unauthorized effects.
    /// No intermediate result escapes on refusal or uncertain commit.
    pub async fn resume<T>(
        &mut self,
        read: Current<'_, impl Guard>,
        permit: &impl Guard,
        local: impl AsyncFnOnce(&mut PgConnection) -> Result<T, Refused>,
    ) -> Result<T, Refused> {
        if self.0.is_in_transaction() {
            return Err(Refused);
        }
        let Current {
            command,
            pinned,
            guard,
        } = read;
        let action = Action::ReadCurrent(pinned);
        let envelope = command.envelope()?;
        let op = Operation {
            admitted: Admitted {
                command,
                action,
                guard: &guard,
            },
            position: command
                .expected
                .position
                .checked_add(1)
                .ok_or(Refused)?,
            digest: Canonical::digest(&envelope),
        };
        let extra = Admitted {
            command,
            action,
            guard: permit,
        };
        let mut tx = self.0.begin().await?;
        let decision = async {
            let state = op
                .resolve(
                    &mut tx,
                    &envelope,
                    Some(self.1),
                    Some(&extra),
                    Replay::Current,
                )
                .await?;
            let State::Active(receipt) = &state else {
                return Err(Refused);
            };
            if receipt.head != pinned {
                return Err(Refused);
            }
            let output = local(&mut tx).await?;
            self.1.verify(&mut tx, pinned).await?;
            extra.check(Stage::Commit, Some(&state))?;
            op.check(Stage::Commit, Some(&state))?;
            Ok(output)
        }
        .await;
        match decision {
            Ok(output) => {
                tx.commit().await?;
                Ok(output)
            },
            Err(reason) => {
                tx.rollback().await?;
                Err(reason)
            },
        }
    }
}
