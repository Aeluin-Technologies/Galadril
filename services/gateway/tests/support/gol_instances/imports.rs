//! Imports must retain every RLS coordinate and an exact source head.

use anyhow::{Context, Result, ensure};

use super::super::{Conflict, InstanceScope, InstanceStore, PgInstanceStore};
use super::fixture::{Guard, create, id, ready_file, sample_scope, update};
use crate::application::ports::instances::{DocumentImport, ImportReceipt};

pub(super) async fn assert_source_pin(store: &PgInstanceStore) -> Result<()> {
    let source = sample_scope();
    let destination = InstanceScope {
        installation_id: id(),
        capability_id: "fixture.review".into(),
        ..source.clone()
    };
    let mut first = create(&source);
    let document = id().replace('-', "");
    ready_file(store, &source, &document).await?;
    first.instance.body.documents.push(document);
    let row = store.commit(&source, &first, &Guard(true)).await?;
    let mut transfer = create(&destination);
    transfer
        .instance
        .body
        .documents
        .clone_from(&row.body.documents);
    let receipt = || ImportReceipt {
        installation_id: source.installation_id.clone(),
        selection: DocumentImport {
            capability_id: source.capability_id.clone(),
            version: "1".into(),
            revision: id(),
            instance_id: row.instance_id.clone(),
            expected_revision: 1,
            definition: row.definition.clone(),
        },
    };
    transfer.document_import = Some(receipt());

    for foreign in [
        InstanceScope {
            tenant_id: "other".into(),
            ..destination.clone()
        },
        InstanceScope {
            workspace_id: id(),
            ..destination.clone()
        },
        InstanceScope {
            owner_id: "other".into(),
            ..destination.clone()
        },
    ] {
        let mut command = create(&foreign);
        command.document_import = Some(receipt());
        // Each destination has a valid file of its own. Only the foreign
        // source pin must prevent this transaction from committing.
        let local = id().replace('-', "");
        ready_file(store, &foreign, &local).await?;
        command.instance.body.documents.push(local);
        let error = store
            .commit(&foreign, &command, &Guard(true))
            .await
            .err()
            .context("Imported through another RLS scope")?;
        ensure!(error.is::<Conflict>());
        ensure!(
            store
                .get(&foreign, &command.instance.instance_id)
                .await?
                .is_none()
        );
    }
    let saved = store.commit(&destination, &transfer, &Guard(true)).await?;
    ensure!(
        store.commit(&destination, &transfer, &Guard(true)).await? == saved
    );
    store.commit(&source, &update(&row), &Guard(true)).await?;
    let error = store
        .commit(&destination, &transfer, &Guard(true))
        .await
        .err()
        .context("Replay followed a newer source revision")?;
    ensure!(error.is::<Conflict>());
    ensure!(store.get(&destination, &saved.instance_id).await? == Some(saved));
    Ok(())
}
