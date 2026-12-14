use anyhow::{Result, ensure};
use galadril_ontology::instance::{DefinitionPin, InstanceReference};
use serde_json::json;

use super::super::{
    Instance, InstanceCommit, InstanceQuery, InstanceScope, InstanceStore,
    PgInstanceStore,
};
use super::fixture::{Guard, create, id, update};

fn point_to(
    relation: &mut InstanceCommit,
    target: &DefinitionPin,
    id: &str,
) -> Result<()> {
    relation
        .instance
        .body
        .roles
        .insert("item".into(), vec![id.to_owned()]);
    relation.validated.references = vec![InstanceReference {
        member: "item".into(),
        instance_id: id.to_owned(),
        target: target.target()?,
    }];
    Ok(())
}

pub(super) async fn assert_links(
    store: &PgInstanceStore,
    scope: &InstanceScope,
    target: &Instance,
) -> Result<()> {
    let mut relation = create(scope);
    relation.instance.definition.kind = "relation".into();
    relation.instance.definition.symbol = "Contains".into();
    let document = "b".repeat(32);
    relation.instance.body.documents.push(document.clone());
    point_to(&mut relation, &target.definition, &target.instance_id)?;
    ensure!(store.commit(scope, &relation, &Guard(true)).await.is_err());
    let mut tx = store.database.tenant(&scope.tenant_id).await?;
    sqlx::query(
        "INSERT INTO pengolo_records
        (tenant_id,kind,id,owner_id,expires_at,updated_at,data)
        VALUES ($1,'file',$2,$3,4102444800000,1,'{\"status\":\"ready\"}')",
    )
    .bind(&scope.tenant_id)
    .bind(&document)
    .bind(&scope.owner_id)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    let mut project = scope.clone();
    project.workspace_id = id();
    project.owner_id = format!("project:{}", project.workspace_id);
    let mut attachment = create(&project);
    attachment.writer_id.clone_from(&scope.owner_id);
    attachment.instance.body.documents.push(document.clone());
    // A personal file cannot be introduced into a shared project by its owner.
    ensure!(
        store
            .commit(&project, &attachment, &Guard(true))
            .await
            .is_err()
    );
    let mut tx = store.database.tenant(&scope.tenant_id).await?;
    let shared = "a".repeat(32);
    sqlx::query(
        "INSERT INTO pengolo_records
        (tenant_id,kind,id,owner_id,project_id,expires_at,updated_at,data)
        VALUES ($1,'file',$2,$3,replace($4,'-',''),4102444800000,1,'{\"status\":\"ready\"}')",
    )
    .bind(&scope.tenant_id)
    .bind(&shared)
    .bind(&scope.owner_id)
    .bind(&project.workspace_id)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    attachment.instance.body.documents = vec![shared];
    let saved = store.commit(&project, &attachment, &Guard(true)).await?;
    let mut member = update(&saved);
    member.writer_id = "bob".into();
    ensure!(
        store
            .commit(&project, &member, &Guard(false))
            .await
            .is_err()
    );
    store.commit(&project, &member, &Guard(true)).await?;
    relation.instance.definition.generation = "d".repeat(32);
    ensure!(store.commit(scope, &relation, &Guard(true)).await.is_err());
    relation
        .instance
        .definition
        .generation
        .clone_from(&target.definition.generation);
    point_to(&mut relation, &target.definition, &id())?;
    ensure!(store.commit(scope, &relation, &Guard(true)).await.is_err());
    point_to(&mut relation, &target.definition, &target.instance_id)?;
    let linked = store.commit(scope, &relation, &Guard(true)).await?;
    let mut query = InstanceQuery {
        symbol: "Contains".into(),
        instance_id: Some(linked.instance_id.clone()),
        related_to: Some(target.instance_id.clone()),
        document_id: Some(document.clone()),
        fields: linked.body.fields.clone(),
        limit: 1,
        after: None,
    };
    ensure!(
        store.search(scope, &query).await?.as_slice() ==
            std::slice::from_ref(&linked)
    );
    query.instance_id = Some(id());
    ensure!(store.search(scope, &query).await?.is_empty());
    query.instance_id = None;
    query.fields.insert("tags".into(), json!(["A"]));
    ensure!(store.search(scope, &query).await?.is_empty());
    let mut retire = update(target);
    retire.instance.state = "retired".into();
    ensure!(store.commit(scope, &retire, &Guard(true)).await.is_err());
    let mut change_type = update(target);
    change_type.migrate_from = Some(target.definition.clone());
    change_type.instance.definition.module_version = "2.0.0".into();
    change_type.instance.definition.generation = "d".repeat(32);
    change_type.instance.definition.sha256 = "e".repeat(64);
    ensure!(
        store
            .commit(scope, &change_type, &Guard(true))
            .await
            .is_err()
    );
    let mut tx = store.database.tenant(&scope.tenant_id).await?;
    sqlx::query("DELETE FROM pengolo_records WHERE kind='file' AND id=$1")
        .bind(document)
        .execute(&mut *tx)
        .await?;
    tx.commit().await?;
    query.fields.clear();
    ensure!(store.search(scope, &query).await?.is_empty());
    let mut unlink = update(&linked);
    unlink.instance.state = "retired".into();
    store.commit(scope, &unlink, &Guard(true)).await?;
    Ok(())
}
