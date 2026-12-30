//! An explicit Registry research turn delegates text processing to one
//! installed specialist. No model or plugin receives a tool capability.

use sha2::{Digest, Sha256};

use super::*;

/// Require an explicit selection on a fresh isolated project conversation.
pub(super) fn requested(input: &SendInput) -> bool {
    input.model_alias == "registry" &&
        input.execution_mode.as_deref() == Some("research") &&
        input.project_id.is_some() &&
        !input.temporary &&
        input.chat_id.is_none() &&
        input.agent_ids.len() == 1 &&
        input.file_ids.is_empty() &&
        input.graph_context.is_none() &&
        input.web_query.is_none() &&
        !input.web_search &&
        !input.with_library &&
        !input.share_with_isolated_reviewers &&
        input.plugin_context.is_none() &&
        input.resume_source.is_none()
}

/// Pin the actual official skill and exact text. Scribe checks that the
/// selected algorithm registered this skill as its text driver.
pub(super) fn admission(
    catalog: &CapabilityCatalog,
    tenant: &str,
    generation: &str,
    input: &SendInput,
    context: &str,
) -> Result<String> {
    ensure!(
        requested(input) && private_context(catalog, Some(context))?,
        "An isolated text workflow is required"
    );
    let specialist = plugin_specialists(catalog)?
        .into_iter()
        .find(|item| Some(&item.id) == input.agent_ids.first())
        .context("Select an installed text specialist")?;
    let skills: Vec<String> = parse(
        specialist
            .data
            .get("skillIds")
            .cloned()
            .context("Missing skill")?,
    )?;
    let [skill] = skills.as_slice() else {
        anyhow::bail!("Select one text workflow skill")
    };
    let tools = agent_tools(catalog, &skills, Some(&input.model_alias))?;
    ensure!(
        !catalog.sealed_capability(skill) &&
            catalog.execution_allowed(skill, Some(context)) &&
            tools
                .iter()
                .all(|id| catalog.execution_allowed(id, Some(context))) &&
            mcp::mediated_tools(catalog, &tools, Some(context)) &&
            catalog
                .capabilities
                .iter()
                .filter(|item| item.kind == CapabilityKind::Algorithm &&
                    tools.contains(&item.id))
                .count() ==
                1,
        "Text workflow unavailable"
    );
    Ok(pin(tenant, generation, context, skill, &input.prompt))
}

fn pin(
    tenant: &str,
    generation: &str,
    context: &str,
    skill: &str,
    prompt: &str,
) -> String {
    let identity =
        ["text-v1", tenant, generation, context, skill, prompt].join("\0");
    format!("{:x}", Sha256::digest(identity))
}

impl PengoloService {
    /// This reserved key cannot be forged via writes to the state archive.
    pub(super) async fn text_workflow_pin(
        &self,
        actor: &Principal<'_>,
        generation: &Record,
        input: &SendInput,
    ) -> Result<Value> {
        ensure!(
            matches!(
                generation.data.get("status").and_then(Value::as_str),
                Some("pending" | "running")
            ) && generation.project_id == input.project_id,
            "Text generation unavailable"
        );
        let project_id =
            input.project_id.as_deref().context("Missing project")?;
        let project = self.project(actor, project_id).await?;
        let catalog = self.active_mcp_catalog(actor).await?;
        let context = registered_context(
            &catalog,
            execution_context(&project)?.as_deref(),
        )?
        .context("Missing text workflow context")?;
        let expected = admission(
            &catalog,
            actor.tenant,
            &generation.id,
            input,
            &context,
        )?;
        ensure!(
            generation
                .data
                .get(TEXT_WORKFLOW_PIN)
                .and_then(Value::as_str) ==
                Some(expected.as_str()),
            "Text generation changed"
        );
        Ok(Value::String(expected))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_research_excludes_ambient_authority_and_implicit_execution()
    -> Result<()> {
        let selection = json!({
            "modelAlias": "registry", "executionMode": "research",
            "agentIds": ["a".repeat(32)], "projectId": "p".repeat(32),
            "prompt": "survey", "idempotencyKey": uuid::Uuid::new_v4().to_string()
        });
        let input = SendInput::parse(selection.clone())?;
        assert!(requested(&input));
        for (field, value) in [
            ("modelAlias", json!("other")),
            ("executionMode", json!("chat")),
            ("chatId", json!("b".repeat(32))),
            ("agentIds", json!([])),
            ("agentIds", json!(["a".repeat(32), "b".repeat(32)])),
            ("projectId", Value::Null),
            ("withLibrary", json!(true)),
            ("webSearch", json!(true)),
            ("fileIds", json!(["f".repeat(32)])),
            ("resumeSource", json!("d".repeat(32))),
        ] {
            let mut denied = selection.clone();
            denied
                .as_object_mut()
                .context("Invalid test")?
                .insert(field.to_owned(), value);
            assert!(
                !SendInput::parse(denied)
                    .is_ok_and(|candidate| requested(&candidate)),
                "{field}"
            );
        }
        Ok(())
    }

    #[test]
    fn text_workflow_needs_a_live_nonsealed_official_skill() -> Result<()> {
        let context = "survey.study";
        let skill = "survey.skill.collect";
        let catalog = CapabilityCatalog::parse(&serde_json::to_vec(
            &json!({
                "schema_version": 1,
                "capabilities": [
                    {
                        "id": skill, "plugin_id": "survey", "plugin_version": "1",
                        "kind": "skill", "targets": ["scribe"],
                        "name": "Collect", "description": "Review text",
                        "parameters_schema": {"type":"object"},
                        "compatibility": {"requires": ["survey.algorithm.review"]},
                        "execution_profile": {"requires_context": context}
                    },
                    {
                        "id": "survey.algorithm.review", "plugin_id": "survey",
                        "plugin_version": "1", "kind": "algorithm", "targets": ["scribe"],
                        "name": "Review", "description": "Review text",
                        "parameters_schema": {"type":"object"},
                        "execution_profile": {
                            "requires_context": context,
                            "contexts": [{"id": context, "name": "Study", "privacy": "pseudonymized"}]
                        }
                    }
                ]
            }),
        )?)?;
        let specialists = plugin_specialists(&catalog)?;
        let official = specialists.first().context("Missing specialist")?;
        let mut input = SendInput::parse(json!({
            "modelAlias": "registry", "executionMode": "research",
            "agentIds": [official.id], "projectId": "a".repeat(32),
            "prompt": "survey", "idempotencyKey": uuid::Uuid::new_v4().to_string()
        }))?;
        let admitted = |catalog: &CapabilityCatalog, input: &SendInput| {
            admission(catalog, "tenant_a", "generation", input, context)
        };
        assert_eq!(
            admitted(&catalog, &input)?,
            pin("tenant_a", "generation", context, skill, "survey")
        );
        let mut sealed = catalog.clone();
        sealed
            .capabilities
            .first_mut()
            .context("Missing skill")?
            .execution_profile
            .isolation = crate::domain::capabilities::Isolation::Sealed;
        assert!(admitted(&sealed, &input).is_err());
        input.agent_ids = vec!["a".repeat(32)];
        assert!(admitted(&catalog, &input).is_err());
        Ok(())
    }

    #[test]
    fn admission_matches_the_scribe_wire_identity() {
        assert_eq!(
            pin(
                "tenant_a",
                "generation",
                "survey.study",
                "survey.skill.collect",
                "Échantillon\n1"
            ),
            "4e31b4a61b69ff2d43a09bff27d358c0d99d190efb46daddced3e9566dd36379"
        );
    }
}
