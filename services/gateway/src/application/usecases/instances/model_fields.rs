//! A generation can disclose only approved scalar fields from its pinned root.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::Instance;
use serde_json::{Value, json};

use super::{Installation, InstanceService};
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::Principal;
use crate::domain::pengolo::FieldConsent;

fn eligible(value: &Value, actor: &Principal<'_>) -> bool {
    match value {
        Value::Bool(_) => true,
        Value::String(text) => {
            !text.trim().is_empty() &&
                text.len() <= 1024 &&
                !text.chars().any(char::is_control) &&
                !text.contains(actor.tenant) &&
                !text.contains(actor.user) &&
                !text
                    .split(|ch: char| !ch.is_ascii_hexdigit() && ch != '-')
                    .any(|token| uuid::Uuid::parse_str(token).is_ok())
        },
        _ => false,
    }
}

struct Selection<'a> {
    root: &'a str,
    revision: u64,
    digest: &'a str,
    fields: &'a [String],
    numeric: bool,
}

impl InstanceService {
    /// Resolve only explicitly requested model fields from the same revision
    /// as the authorized graph root. The model context itself stays redacted.
    pub(crate) async fn observation_fields(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        root: &Instance,
        fields: &[String],
    ) -> Result<Value> {
        self.project_fields(
            actor,
            installation,
            Selection {
                root: &root.instance_id,
                revision: root.revision,
                digest: &root.definition.sha256,
                fields,
                numeric: true,
            },
        )
        .await
    }

    /// Re-admit the current root and participants for the model sink.
    /// No business record, actor coordinate or file travels in the response.
    pub(crate) async fn selected_facts(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        root: &str,
        consent: &FieldConsent,
    ) -> Result<Value> {
        consent.validate()?;
        self.project_fields(
            actor,
            installation,
            Selection {
                root,
                revision: consent.expected_revision,
                digest: &consent.expected_digest,
                fields: &consent.selected_fields,
                numeric: false,
            },
        )
        .await
    }

    async fn project_fields(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        selection: Selection<'_>,
    ) -> Result<Value> {
        let root = selection.root;
        let session = self.session(actor, installation).await?;
        let row = session.load(root).await?;
        ensure!(
            row.state == "active" &&
                row.definition.kind == "entity" &&
                row.revision == selection.revision &&
                row.definition.sha256 == selection.digest,
            "Stale field selection"
        );
        let allowed = session
            .declaration
            .model_fields
            .get(&row.definition.symbol)
            .context("Field selection unavailable")?;
        let validated = session.admit(&row, InstanceOperation::Model).await?;
        session
            .endpoints(&row, &validated, InstanceOperation::Model, &[])
            .await?;
        let mut fields = BTreeMap::new();
        for name in selection.fields {
            ensure!(
                allowed.contains(name) &&
                    !validated
                        .references
                        .iter()
                        .any(|link| link.member == *name),
                "Field selection unavailable"
            );
            let value = row
                .body
                .fields
                .get(name)
                .filter(|value| {
                    eligible(value, actor) ||
                        (selection.numeric && value.is_number())
                })
                .context("Field selection unavailable")?;
            fields.insert(name, value);
        }
        ensure!(session.load(root).await? == row, "Stale field selection");
        session.read_checked(&row, InstanceOperation::Model).await?;
        session.recheck_release().await?;
        Ok(
            json!({"fields": fields, "revision":row.revision, "sha256":row.definition.sha256}),
        )
    }
}
