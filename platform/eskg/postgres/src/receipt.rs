//! Atomic publication and exact reconciliation of all private effect rows.

use sqlx::{PgConnection, Row};

use crate::binding::recording;
use crate::postgres::{Operation, clock};
use crate::{
    Action, Candidate, Canonical, Commitment, Guard, Head, Posting, Receipt,
    Refused, Scope, Stage, State,
};

pub(crate) async fn publish(
    conn: &mut PgConnection,
    op: &Operation<'_, impl Guard>,
    recorded_at: i64,
    result: &Candidate,
) -> Result<State, Refused> {
    let c = op.admitted.command;
    let tenant = c.scope.tenant.as_str();
    let domain = c.scope.domain.as_str();
    let proof_recorded_at = clock(conn).await?;
    if !(recorded_at..=proof_recorded_at).contains(&result.produced_at) {
        return Err(Refused);
    }
    sqlx::query("INSERT INTO eskg.result VALUES($1,$2,$3,$4,$5,$6,sha256($6),$7,sha256($7))")
        .bind(tenant).bind(domain).bind(op.position).bind(result.produced_at)
        .bind(proof_recorded_at).bind(result.output.bytes()).bind(result.proof.bytes())
        .execute(&mut *conn).await?;
    op.check(Stage::Proof, None)?;
    let inputs: Vec<&[u8]> =
        result.postings.iter().map(|p| p.input.as_slice()).collect();
    let consumers: Vec<&[u8]> = result
        .postings
        .iter()
        .map(|p| p.consumer.as_slice())
        .collect();
    let written = sqlx::query(
        "INSERT INTO eskg.posting SELECT $1,$2,$3,n::integer,i,c
         FROM unnest($4::bytea[],$5::bytea[]) WITH ORDINALITY AS p(i,c,n)",
    )
    .bind(tenant)
    .bind(domain)
    .bind(op.position)
    .bind(inputs)
    .bind(consumers)
    .execute(&mut *conn)
    .await?;
    if usize::try_from(written.rows_affected()) != Ok(result.postings.len()) {
        return Err(Refused);
    }
    op.check(Stage::Postings, None)?;
    sqlx::query("INSERT INTO eskg.outbox VALUES($1,$2,$3,$4,sha256($4))")
        .bind(tenant)
        .bind(domain)
        .bind(op.position)
        .bind(result.delivery.bytes())
        .execute(&mut *conn)
        .await?;
    op.check(Stage::Intent, None)?;
    let known_at = clock(conn).await?;
    if known_at < proof_recorded_at {
        return Err(Refused);
    }
    let mut receipt = Receipt {
        head: Head {
            position: op.position,
            digest: [0; 32],
        },
        recorded_at,
        proof_recorded_at,
        known_at,
        result: result.clone(),
    };
    receipt.head.digest = receipt.commitment(op.digest);
    let anchor = receipt.head.digest.as_slice();
    sqlx::query("INSERT INTO eskg.activation VALUES($1,$2,$3,$4,$5)")
        .bind(tenant)
        .bind(domain)
        .bind(op.position)
        .bind(known_at)
        .bind(anchor)
        .execute(&mut *conn)
        .await?;
    let advanced=sqlx::query(
        "UPDATE eskg.frontier SET position=$3,anchor=$4,known_at=$5
         WHERE tenant=$1 AND domain_key=$2 AND position=$6 AND anchor=$7 AND epoch=$8"
    ).bind(tenant).bind(domain).bind(op.position).bind(anchor).bind(known_at)
        .bind(c.expected.position).bind(c.expected.digest.as_slice()).bind(c.fence)
        .execute(&mut *conn).await?;
    let consumed=sqlx::query("DELETE FROM eskg.pending WHERE tenant=$1 AND domain_key=$2 AND position=$3")
        .bind(tenant).bind(domain).bind(op.position).execute(conn).await?;
    if advanced.rows_affected() != 1 || consumed.rows_affected() != 1 {
        return Err(Refused);
    }
    let state = State::Active(receipt);
    op.check(Stage::Published, Some(&state))?;
    Ok(state)
}

fn pin(value: Vec<u8>) -> Result<Commitment, Refused> {
    value.try_into().map_err(|_| Refused)
}

pub(crate) async fn recover(
    conn: &mut PgConnection,
    op: &Operation<'_, impl Guard>,
    recorded_at: i64,
) -> Result<State, Refused> {
    let (receipt, digest) =
        load(conn, &op.admitted.command.scope, op.position).await?;
    if digest != op.digest || receipt.recorded_at != recorded_at {
        return Err(Refused);
    }
    if let Action::Activate(proposed) = op.admitted.action &&
        *proposed != receipt.result
    {
        return Err(Refused);
    }
    if let Action::ReadCurrent(pinned) = op.admitted.action &&
        receipt.head != pinned
    {
        return Err(Refused);
    }
    Ok(State::Active(receipt))
}

pub(crate) async fn load(
    conn: &mut PgConnection,
    scope: &Scope,
    position: i64,
) -> Result<(Receipt, Commitment), Refused> {
    let tenant = scope.tenant.as_str();
    let domain = scope.domain.as_str();
    let row=sqlx::query(
        "SELECT j.envelope,j.recorded_at,j.recording,j.digest,j.actor,j.request_key,j.business_key,
                 a.known_at,a.anchor,r.produced_at,r.proof_recorded_at,r.body,r.body_pin,r.proof,r.proof_pin,o.intent,o.pin
         FROM eskg.activation a JOIN eskg.result r USING(tenant,domain_key,position)
         JOIN eskg.outbox o USING(tenant,domain_key,position)
         JOIN eskg.journal j USING(tenant,domain_key,position)
         LEFT JOIN eskg.pending p USING(tenant,domain_key,position)
         WHERE a.tenant=$1 AND a.domain_key=$2 AND a.position=$3 AND p.position IS NULL"
    ).bind(tenant).bind(domain).bind(position).fetch_one(&mut *conn).await?;
    let recorded_at: i64 = row.try_get("recorded_at")?;
    let envelope: &[u8] = row.try_get("envelope")?;
    let digest = Canonical::digest(envelope);
    if digest != pin(row.try_get("digest")?)? ||
        recording(digest, recorded_at) != pin(row.try_get("recording")?)?
    {
        return Err(Refused);
    }
    scope.verify_indexes(
        envelope,
        pin(row.try_get("actor")?)?,
        row.try_get("request_key")?,
        row.try_get("business_key")?,
    )?;
    let entries=sqlx::query(
        "SELECT ordinal,input,consumer FROM eskg.posting
         WHERE tenant=$1 AND domain_key=$2 AND position=$3 ORDER BY ordinal LIMIT 1025"
    ).bind(tenant).bind(domain).bind(position).fetch_all(conn).await?;
    let mut postings = Vec::with_capacity(entries.len());
    for entry in entries {
        let ordinal: i32 = entry.try_get("ordinal")?;
        if usize::try_from(ordinal) != Ok(postings.len() + 1) {
            return Err(Refused);
        }
        postings.push(Posting {
            input: pin(entry.try_get("input")?)?,
            consumer: pin(entry.try_get("consumer")?)?,
        });
    }
    let result = Candidate {
        produced_at: row.try_get("produced_at")?,
        output: Canonical::checked(
            row.try_get("body")?,
            pin(row.try_get("body_pin")?)?,
        )?,
        proof: Canonical::checked(
            row.try_get("proof")?,
            pin(row.try_get("proof_pin")?)?,
        )?,
        delivery: Canonical::checked(
            row.try_get("intent")?,
            pin(row.try_get("pin")?)?,
        )?,
        postings,
    };
    result.validate()?;
    let receipt = Receipt {
        head: Head {
            position,
            digest: pin(row.try_get("anchor")?)?,
        },
        recorded_at,
        proof_recorded_at: row.try_get("proof_recorded_at")?,
        known_at: row.try_get("known_at")?,
        result,
    };
    if receipt.commitment(digest) != receipt.head.digest ||
        !(recorded_at..=receipt.proof_recorded_at)
            .contains(&receipt.result.produced_at) ||
        receipt.proof_recorded_at > receipt.known_at
    {
        return Err(Refused);
    }
    Ok((receipt, digest))
}
