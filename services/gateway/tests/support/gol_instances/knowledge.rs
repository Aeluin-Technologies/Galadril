//! Exercise the real RLS journal under synthetic host admission.
use std::collections::BTreeMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

use anyhow::{Context, Result, ensure};
use eskg_core::Key;
use eskg_gol::maintenance::{Cut, State};
use eskg_postgres::{Canonical, Refused};
use galadril_ontology::certification::Pin;
use galadril_ontology::rules::Program;

use super::super::{
    CommitGuard, Instance, InstanceScope, InstanceStore, PgInstanceStore,
};
use super::fixture::{ExpectedPrevious, Guard, create, sample_scope, update};
use crate::application::ports::instances::Projection;
use crate::application::ports::instances::ProjectionRecovery::{
    Current, Predecessor,
};

/// Deliberately empty answers still require custody of the exact source.
async fn generation(
    store: &PgInstanceStore,
    scope: &InstanceScope,
    row: &Instance,
) -> Result<Arc<State>> {
    let origin = store.origin(scope, row).await.context("Read row origin")?;
    let payload = serde_json::to_vec(&(row, origin.writer, origin.request))?;
    let cut = Cut {
        tenant: Key::new(&scope.tenant_id)
            .map_err(|_| Refused)
            .context("Invalid tenant key")?,
        domain: Key::new(&row.instance_id)
            .map_err(|_| Refused)
            .context("Invalid domain key")?,
        tenant_pin: [1; 32],
        pin: Pin::new([2; 32], [3; 32], Canonical::digest(&payload))?,
        revision: row.revision,
        claims: BTreeMap::new(),
        proofs: Vec::new(),
    };
    let program = Program::compile(
        "domain Tag = A | B; input Seen(Tag); output Listed(Tag);
         rule seed: Listed(?x) :- Seen(?x);",
    )?;
    Ok(Arc::new(
        State::rebuild(&program, cut)
            .map_err(|_| Refused)
            .context("Rebuild empty GOL cut")?,
    ))
}

/// Allow recording but withdraw authority before activation.
struct RecordOnly(AtomicUsize);

#[async_trait::async_trait]
impl CommitGuard for RecordOnly {
    async fn recheck(&self, _: Option<&Instance>) -> Result<()> {
        ensure!(
            self.0.fetch_add(1, Ordering::SeqCst) == 0,
            "Activation denied"
        );
        Ok(())
    }
}

/// Inspect the committed correction independently of the adapter's reply.
async fn assert_correction(
    store: &PgInstanceStore,
    row: &Instance,
    position: i64,
    anchor: [u8; 32],
) -> Result<()> {
    let mut tx = store.database.tenant(&row.tenant_id).await?;
    sqlx::query("SELECT set_config('app.eskg_domain',$1,true)")
        .bind(&row.instance_id)
        .execute(&mut *tx)
        .await?;
    let consistent: bool = sqlx::query_scalar(
        "SELECT f.position=$3 AND f.anchor=$4
            AND p.position IS NOT DISTINCT FROM
                CASE WHEN f.position=1 THEN j.position END
            AND (r.position IS NOT NULL)=(f.position=2)
            AND (o.position IS NOT NULL)=(f.position=2)
            AND a.anchor IS NOT DISTINCT FROM
                CASE WHEN f.position=2 THEN f.anchor END
         FROM eskg.journal j
         LEFT JOIN eskg.result r USING (tenant,domain_key,position)
         LEFT JOIN eskg.outbox o USING (tenant,domain_key,position)
         LEFT JOIN eskg.activation a USING (tenant,domain_key,position)
         JOIN eskg.frontier f USING (tenant,domain_key)
         LEFT JOIN eskg.pending p USING (tenant,domain_key)
         WHERE j.tenant=$1 AND j.domain_key=$2 AND j.position=2",
    )
    .bind(&row.tenant_id)
    .bind(&row.instance_id)
    .bind(position)
    .bind(anchor.as_slice())
    .fetch_one(&mut *tx)
    .await?;
    tx.commit().await?;
    ensure!(consistent, "Inconsistent journal at frontier {position}");
    Ok(())
}

pub(super) async fn assert_publication(store: &PgInstanceStore) -> Result<()> {
    let scope = sample_scope();
    let first = store
        .commit(&scope, &create(&scope), &Guard(true))
        .await
        .context("Create source instance")?;
    let initial = generation(store, &scope, &first)
        .await
        .context("Prepare initial generation")?;
    let projection =
        |current, state: &Arc<State>, predecessor, recover| Projection {
            scope: &scope,
            principal: &scope.owner_id,
            channel: ("browser", "ontology_exploration"),
            current,
            authority: [4; 32],
            predecessor,
            recover,
            state: Arc::clone(state),
        };
    let original =
        |head, recovery| projection(head, &initial, [0; 32], recovery);
    let anchor = store
        .publish_knowledge(original(&first, None), &ExpectedPrevious(&first))
        .await
        .context("Record and activate first generation")?;
    ensure!(
        store
            .publish_knowledge(
                original(&first, Some(Current(anchor))),
                &ExpectedPrevious(&first)
            )
            .await
            .context("Recover initial current anchor")? ==
            anchor
    );

    let mut correction = update(&first);
    correction.instance.body.fields.clear();
    let next = store
        .commit(&scope, &correction, &ExpectedPrevious(&first))
        .await
        .context("Commit source correction")?;
    let revised = generation(store, &scope, &next)
        .await
        .context("Prepare successor generation")?;
    let guard = ExpectedPrevious(&next);
    let successor = |recovery| projection(&next, &revised, anchor, recovery);
    let denied = RecordOnly(AtomicUsize::new(0));
    let refusal = store
        .publish_knowledge(successor(None), &denied)
        .await
        .err()
        .context("Activated despite withdrawn authority")?;
    ensure!(
        denied.0.load(Ordering::SeqCst) == 2,
        "Correction failed before activation check: {refusal}"
    );
    assert_correction(store, &next, 1, anchor)
        .await
        .context("Inspect pending correction after denied activation")?;

    // Keep the locked GOL head current so that the journal itself must refuse.
    for (operation, recovery) in [
        ("historical write", None),
        ("stale current read", Some(Current(anchor))),
        ("wrong predecessor", Some(Predecessor([0; 32]))),
    ] {
        let refusal = store
            .publish_knowledge(original(&next, recovery), &guard)
            .await
            .err()
            .with_context(|| format!("Accepted {operation}"))?;
        ensure!(refusal.is::<Refused>(), "Unexpected {operation}: {refusal}");
    }
    ensure!(
        store
            .publish_knowledge(
                original(&next, Some(Predecessor(anchor))),
                &guard
            )
            .await
            .context("Recover predecessor during pending correction")? ==
            anchor
    );
    let active = store
        .publish_knowledge(successor(None), &guard)
        .await
        .context("Resume correction under restored authority")?;
    ensure!(active != anchor);
    assert_correction(store, &next, 2, active)
        .await
        .context("Inspect committed correction after retry")?;
    ensure!(
        store
            .publish_knowledge(successor(Some(Current(active))), &guard)
            .await
            .context("Recover corrected current anchor")? ==
            active
    );
    Ok(())
}
