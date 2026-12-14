use std::sync::atomic::Ordering;

use anyhow::{Result, ensure};
use serde_json::json;

use super::fixture::{actor, install, item, service};
use crate::application::usecases::authorization::QueryContext;

#[tokio::test]
async fn qualifications_require_a_live_transfer_of_the_selected_document()
-> Result<()> {
    let destination = install();
    let mut origin = install();
    origin.workspace_id.clone_from(&destination.workspace_id);
    let mut source = item(&origin);
    source.body.documents.push("a".repeat(32));
    source
        .body
        .fields
        .insert("sha256".into(), json!("ab".repeat(32)));
    source
        .body
        .assertions
        .push(galadril_ontology::instance::Assertion {
            field: "sha256".into(),
            document: "a".repeat(32),
        });
    let target = item(&destination);
    let context = QueryContext::default();
    let user = actor(&context);
    let request = json!({
        "request_id": uuid::Uuid::new_v4(),
        "instance_id": target.instance_id,
        "expected_revision": 0,
        "state": "active",
        "definition": target.definition,
        "body": {"documents": source.body.documents},
        "document_import": {
            "capability_id": "input.collect",
            "version": "1.0.0",
            "revision": origin.revision,
            "instance_id": source.instance_id,
            "expected_revision": source.revision,
            "definition": source.definition
        }
    });
    let (api, store) =
        service(vec![source.clone()], 3, Some(source.instance_id.clone()));
    ensure!(
        api.commit(
            &user,
            &destination,
            serde_json::from_value(request.clone())?
        )
        .await
        .is_err()
    );
    ensure!(!store.committed.load(Ordering::SeqCst));

    for (file, field, assertion, digest) in [
        ("a", "", "a", "ab"),
        ("a", "other", "a", "ab"),
        ("a", "sha256", "b", "ab"),
        ("a", "sha256", "a", "cd"),
        ("a", "sha256", "a", "AB"),
        // The authorized fixture file b has no verified checksum.
        ("b", "sha256", "b", "ab"),
    ] {
        let mut forged = source.clone();
        let mut command = request.clone();
        let Some(document) = command.pointer_mut("/body/documents/0") else {
            anyhow::bail!("Missing fixture document")
        };
        *document = json!(file.repeat(32));
        forged.body.documents = vec![file.repeat(32)];
        forged
            .body
            .fields
            .insert("sha256".into(), json!(digest.repeat(32)));
        forged.body.assertions =
            vec![galadril_ontology::instance::Assertion {
                field: field.into(),
                document: assertion.repeat(32),
            }];
        if field.is_empty() {
            forged.body.assertions.clear();
        }
        let (api, store) = service(vec![forged], 3, None);
        ensure!(
            api.commit(&user, &destination, serde_json::from_value(command)?)
                .await
                .is_err()
        );
        ensure!(!store.committed.load(Ordering::SeqCst));
    }
    let (api, store) = service(vec![source], 3, None);
    for (path, value) in [
        ("/document_import/version", json!("1.1.0")),
        ("/document_import/expected_revision", json!(2)),
        (
            "/document_import/definition/generation",
            json!("d".repeat(32)),
        ),
        ("/body/documents/0", json!("b".repeat(32))),
        ("/document_import/revision", json!(destination.revision)),
    ] {
        let mut changed = request.clone();
        let Some(field) = changed.pointer_mut(path) else {
            anyhow::bail!("Missing fixture member")
        };
        *field = value;
        ensure!(
            api.commit(&user, &destination, serde_json::from_value(changed)?)
                .await
                .is_err()
        );
        ensure!(!store.committed.load(Ordering::SeqCst));
    }
    let saved = api
        .commit(&user, &destination, serde_json::from_value(request)?)
        .await?;
    ensure!(saved.body.documents == ["a".repeat(32)]);
    ensure!(saved.body.fields.is_empty());
    Ok(())
}
