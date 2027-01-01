//! An installation selector is user input, never a portable grant.
//! Only the digest persists with a generation. Every use recomputes it under
//! live model authority, including delivery and temporary transcript reads.

use std::sync::Weak;

use galadril_ontology::instance::{Instance, InstanceBody};
use sha2::{Digest, Sha256};

use super::*;
use crate::application::ports::embedding_profiles::EmbeddingProfile;
use crate::application::usecases::instances::{Installation, InstanceService};
use crate::domain::pengolo::{FieldConsent, PluginSelection};

/// Host-only input to Scribe. The digest covers the exact approved encoders
/// and graph, so re-admission cannot silently switch retrieval spaces.
#[derive(Serialize)]
struct ProfiledModelContext {
    context: Neighborhood,
    embedding_profile: Option<EmbeddingProfile>,
}

impl ProfiledModelContext {
    /// A consent-only binding has no ranker and exports no neighborhood.
    fn ranker_payload(&self) -> Result<Value> {
        if self.embedding_profile.is_none() {
            return Ok(Value::Null);
        }
        Ok(serde_json::to_value(self)?)
    }

    fn bound_digest(&self, consent: Option<&FieldConsent>) -> Result<String> {
        let Some(consent) = consent else {
            return self.digest();
        };
        let root = self.context.instances.first().context("Missing root")?;
        ensure!(
            root.revision == consent.expected_revision &&
                root.definition.sha256 == consent.expected_digest,
            "Stale field consent"
        );
        Ok(format!(
            "{:x}",
            Sha256::digest(serde_json::to_vec(&(self, consent))?)
        ))
    }

    fn digest(&self) -> Result<String> {
        Ok(format!("{:x}", Sha256::digest(serde_json::to_vec(self)?)))
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Neighborhood {
    version: u8,
    instances: Vec<Instance>,
}

impl Neighborhood {
    fn parse(value: Value) -> Result<Self> {
        let mut projection: Self = parse(value)?;
        ensure!(
            projection.version == 1 &&
                (1..=64).contains(&projection.instances.len()),
            "Invalid model neighborhood"
        );
        for row in &mut projection.instances {
            row.body = InstanceBody {
                roles: std::mem::take(&mut row.body.roles),
                ..InstanceBody::default()
            };
        }
        Ok(projection)
    }

    fn references(&self) -> Value {
        let references = self
            .instances
            .iter()
            .map(|row| {
                json!({
                    "instance_id": row.instance_id,
                    "revision": row.revision,
                    "symbol": row.definition.symbol,
                    "kind": row.definition.kind
                })
            })
            .collect::<Vec<_>>();
        json!({"version": self.version, "references":references})
    }
}

impl PengoloService {
    /// Connects instance authority without retaining a cycle through
    /// documents.
    ///
    /// # Errors
    ///
    /// Rejects reconfiguration after startup.
    pub(crate) fn set_plugin_context(
        &self,
        service: Weak<InstanceService>,
    ) -> Result<()> {
        self.plugin_context
            .set(service)
            .map_err(|_| anyhow::anyhow!("Plugin context already configured"))
    }

    fn plugin_scope(
        &self,
        binding: &PluginSelection,
    ) -> Result<(Arc<InstanceService>, Installation)> {
        binding.validate()?;
        let installation = Installation {
            capability_id: binding.capability_id.clone(),
            version: binding.version.clone(),
            revision: binding.revision.clone(),
            workspace_id: binding.workspace_id.clone(),
        };
        let service = self
            .plugin_context
            .get()
            .and_then(Weak::upgrade)
            .context("Plugin context unavailable")?;
        Ok((service, installation))
    }

    /// Narrow the existing Library search to authorized links before any
    /// candidate selection, graph expansion or ranking. Only the browser
    /// endpoint accepts this selector. Model tools cannot supply it.
    pub(crate) async fn browser_document_search(
        &self,
        actor: &Principal<'_>,
        mut input: Value,
    ) -> Result<crate::domain::document_retrieval::SearchPage> {
        use crate::domain::instance_workspace::Workspace;

        let fields =
            input.as_object_mut().context("Invalid document search")?;
        let Some(selector) = fields.remove("pluginContext") else {
            return self.document_search(actor, input).await;
        };
        ensure!(
            !fields.contains_key("projectId") &&
                !fields.contains_key("fileIds"),
            "Conflicting document scope"
        );
        let input =
            crate::domain::document_retrieval::SearchInput::parse(input)?;
        let binding: PluginSelection = parse(selector)?;
        ensure!(binding.facts.is_none(), "Consent belongs to a generation");
        self.verify(actor).await?;
        let (service, installation) = self.plugin_scope(&binding)?;
        let scope = service
            .linked_documents(actor, &installation, &binding.instance_id)
            .await?;
        let project = match Workspace::parse(&installation.workspace_id)? {
            Workspace::Project(id) => Some(id),
            Workspace::Personal(_) => None,
        };
        let input = input.linked(&scope.documents, project)?;
        let page = Box::pin(self.search_documents(actor, input)).await?;
        ensure!(
            page.hits
                .iter()
                .all(|hit| scope.documents.contains(&hit.source_id)) &&
                service
                    .linked_documents(
                        actor,
                        &installation,
                        &binding.instance_id
                    )
                    .await? ==
                    scope,
            "Document links changed"
        );
        Ok(page)
    }

    /// A lexical installation has no model neighborhood to expose on a
    /// consented field read. The full graph is still checked for the digest.
    pub(super) fn plugin_fields_only(
        &self,
        binding: &PluginSelection,
    ) -> bool {
        binding.facts.is_some() &&
            self.documents
                .as_ref()
                .is_some_and(|documents| documents.lexical_only())
    }

    async fn ranker_input(
        &self,
        actor: &Principal<'_>,
        binding: &PluginSelection,
    ) -> Result<ProfiledModelContext> {
        let (service, installation) = self.plugin_scope(binding)?;
        let context = Neighborhood::parse(
            service
                .model_context(actor, &installation, &binding.instance_id)
                .await?,
        )?;
        let embedding_profile = if self.plugin_fields_only(binding) {
            None
        } else {
            Some(
                service
                    .model_embedding_profile(actor, &installation)
                    .await?,
            )
        };
        Ok(ProfiledModelContext {
            context,
            embedding_profile,
        })
    }

    pub(crate) async fn plugin_references(
        &self,
        actor: &Principal<'_>,
        binding: &PluginSelection,
    ) -> Result<Value> {
        let (service, installation) = self.plugin_scope(binding)?;
        let view = service
            .model_context(actor, &installation, &binding.instance_id)
            .await?;
        Ok(Neighborhood::parse(view)?.references())
    }

    /// A conclusion is a separate consent mode without a neighborhood or
    /// ranking surface. Bind the exact authorized answer to this generation.
    async fn deduction_context(
        &self,
        actor: &Principal<'_>,
        binding: &PluginSelection,
    ) -> Result<Option<(String, Value)>> {
        let Some(consent) =
            binding.facts.as_ref().filter(|facts| facts.deduction)
        else {
            return Ok(None);
        };
        let (service, installation) = self.plugin_scope(binding)?;
        let answer = service
            .selected_facts(
                actor,
                &installation,
                &binding.instance_id,
                consent,
            )
            .await?;
        let digest = Sha256::digest(serde_json::to_vec(&(
            "eskg.status.v2",
            binding,
            &answer,
        ))?);
        Ok(Some((format!("{digest:x}"), answer)))
    }

    pub(super) async fn plugin_digest(
        &self,
        actor: &Principal<'_>,
        input: &SendInput,
    ) -> Result<Option<String>> {
        match &input.plugin_context {
            Some(binding) => {
                if let Some((digest, _)) =
                    self.deduction_context(actor, binding).await?
                {
                    return Ok(Some(digest));
                }
                let view = self.ranker_input(actor, binding).await?;
                let digest = view.bound_digest(binding.facts.as_ref())?;
                if let Some(consent) = &binding.facts {
                    let (service, installation) =
                        self.plugin_scope(binding)?;
                    service
                        .selected_facts(
                            actor,
                            &installation,
                            &binding.instance_id,
                            consent,
                        )
                        .await?;
                }
                Ok(Some(digest))
            },
            None => Ok(None),
        }
    }

    pub(crate) async fn generation_plugin_context(
        &self,
        actor: &Principal<'_>,
        generation: &Record,
        temporary: bool,
        facts: bool,
    ) -> Result<Value> {
        ensure!(
            temporary &&
                generation.owner_id == actor.user &&
                generation.project_id.is_none(),
            "Plugin context unavailable"
        );
        let input = SendInput::parse(
            generation
                .data
                .get("input")
                .cloned()
                .context("Missing generation input")?,
        )?;
        let binding =
            input.plugin_context.context("Missing plugin selection")?;
        if let Some((digest, answer)) =
            self.deduction_context(actor, &binding).await?
        {
            ensure!(
                string(&generation.data, "pluginDigest")? == digest,
                "Conclusion changed"
            );
            return Ok(if facts { answer } else { Value::Null });
        }
        let view = self.ranker_input(actor, &binding).await?;
        ensure!(
            string(&generation.data, "pluginDigest")? ==
                view.bound_digest(binding.facts.as_ref())?,
            "Plugin context changed"
        );
        if facts {
            let consent =
                binding.facts.as_ref().context("Missing user consent")?;
            let (service, installation) = self.plugin_scope(&binding)?;
            return service
                .selected_facts(
                    actor,
                    &installation,
                    &binding.instance_id,
                    consent,
                )
                .await;
        }
        view.ranker_payload()
    }

    pub(super) async fn check_plugin_generation(
        &self,
        actor: &Principal<'_>,
        chat: &Record,
        generation: &Record,
        temporary: bool,
    ) -> Result<()> {
        let marker = chat.data.get("pluginGeneration");
        if marker.is_some() ||
            generation.data.pointer("/input/pluginContext").is_some()
        {
            ensure!(
                marker.and_then(Value::as_str) == Some(generation.id.as_str()),
                "Plugin generation changed"
            );
            self.generation_plugin_context(
                actor, generation, temporary, false,
            )
            .await?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::domain::profiled_embedding::fixture;

    fn sample() -> Result<Neighborhood> {
        Neighborhood::parse(json!({
            "version": 1,
            "instances": [{
                "actor_id":"owner", "tenant_id":"tenant", "instance_id":"root",
                "workspace_id":"workspace", "installation_id":"installation", "state":"active",
                "definition": {"symbol":"Sample","kind":"entity","ontology_id":"demo.sample",
                    "source_revision":"source", "generation":"generation","sha256":"digest","module_version":"1.0.0"},
                "revision": 1, "body":{"fields":{"label":"private payload"},"documents":["private file"]}
            }]
        }))
    }

    #[test]
    fn only_the_private_ranker_receives_the_approved_profile() -> Result<()> {
        let binding = ProfiledModelContext {
            context: sample()?,
            embedding_profile: Some(fixture()?),
        };
        let wire = serde_json::to_value(&binding)?;
        assert_eq!(
            wire.get("context"),
            Some(&serde_json::to_value(&binding.context)?)
        );
        assert_eq!(
            wire.get("embedding_profile"),
            Some(&serde_json::to_value(fixture()?)?)
        );
        assert!(
            binding
                .context
                .references()
                .get("embedding_profile")
                .is_none()
        );
        assert!(!serde_json::to_string(&wire)?.contains("private"));
        Ok(())
    }

    #[test]
    fn lexical_consent_is_distinct_from_a_ranked_context() -> Result<()> {
        let mut view = ProfiledModelContext {
            context: sample()?,
            embedding_profile: None,
        };
        let digest = view.digest()?;
        assert_eq!(view.ranker_payload()?, Value::Null);
        view.embedding_profile = Some(fixture()?);
        assert_ne!(digest, view.digest()?);
        assert_ne!(view.ranker_payload()?, Value::Null);
        Ok(())
    }

    #[test]
    fn changing_encoder_roles_invalidates_the_generation() -> Result<()> {
        use galadril_registry::domain::embedding::canonical_sha256;

        let mut binding = ProfiledModelContext {
            context: sample()?,
            embedding_profile: Some(fixture()?),
        };
        let digest = binding.digest()?;
        let profile = binding
            .embedding_profile
            .as_ref()
            .context("Missing profile")?;
        let mut swapped = json!({
            "version":1,"dimension":profile.dimension(),"metric":profile.metric(),
            "query":profile.index(),"index":profile.query()
        });
        let space = canonical_sha256(&swapped)?;
        swapped
            .as_object_mut()
            .context("Missing profile")?
            .insert("space_id".into(), Value::String(space));
        binding.embedding_profile = serde_json::from_value(swapped)?;
        assert_ne!(digest, binding.digest()?);
        Ok(())
    }

    #[test]
    fn projections_exclude_private_payloads_and_pin_revisions() -> Result<()> {
        let neighborhood = sample()?;
        assert!(!serde_json::to_string(&neighborhood)?.contains("private"));
        assert_eq!(
            neighborhood.references(),
            json!({"version":1,"references":[{"instance_id":"root","revision":1,"symbol":"Sample","kind":"entity"}]})
        );
        let mut binding = ProfiledModelContext {
            context: neighborhood,
            embedding_profile: Some(fixture()?),
        };
        let digest = binding.digest()?;
        binding
            .context
            .instances
            .first_mut()
            .context("Missing root")?
            .revision = 2;
        assert_ne!(digest, binding.digest()?);
        Ok(())
    }
}
