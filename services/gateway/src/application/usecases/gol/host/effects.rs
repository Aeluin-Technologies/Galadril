//! Authorize all concrete reads, writes and status observations before
//! signing.

use super::super::Backend;
use super::{
    Access, Actor, Arc, BTreeMap, BTreeSet, CheckedArchive, Context,
    DecisionProvider, Dependency, Digest, EffectAttestation, EffectBatch,
    EffectSubject, ExportRequest, Flow, GolService, Instance,
    InvariantContractError, LabelReceipt, Lease, Name, Operation, ReadBudget,
    ReadSet, Reference, RemoteArchive, RemoteError, RequestedEffect, Result,
    Route, RuntimeError, SchemaPart, Sha256, Worker, access_on_route,
    business, ensure, issue_effect_receipts, owner, policy_failure,
    reference_key, resolve, snapshot, source_instance_id, worker_json_options,
    worker_origin,
};

/// Inputs shared across the initial and post-provisioning revisions.
struct Authority<'a> {
    service: &'a GolService,
    backend: &'a Backend,
    worker: &'a Worker,
    lease: &'a Lease,
    actor: &'a Actor,
    current: &'a RemoteArchive,
    pinned: &'a RemoteArchive,
    same_generation: bool,
    transfer_source: &'a str,
    transfer_revision: &'a str,
}

/// Mutable batch state borrowed only while expanding requests into routes.
struct Review<'a> {
    archives: &'a mut BTreeMap<String, Arc<RemoteArchive>>,
    rechecked: &'a mut BTreeSet<Dependency>,
    budget: &'a mut ReadBudget,
    relationships: &'a DecisionProvider<'a>,
    phase: &'a mut &'static str,
}

struct BoundEffect<Fields> {
    target: Reference,
    access: Access,
    source_transfer: bool,
    projected: Option<Fields>,
}

struct PendingWrite<'a> {
    effect: &'a RequestedEffect,
    access: Access,
    proposal: &'a serde_json::Value,
    target: Reference,
    prepared: snapshot::Snapshot<'a>,
    verified: bool,
}

struct Plan<'a> {
    checked: Vec<Access>,
    root_indices: Vec<usize>,
    writes: Vec<PendingWrite<'a>>,
    provisioned: bool,
    source_digest: Option<sha2::digest::Output<Sha256>>,
}

impl GolService {
    pub(super) async fn authorize_effects(
        &self,
        effects: &[RequestedEffect],
        batch: &mut EffectBatch<'_>,
        phase: &mut &'static str,
        relationships: &DecisionProvider<'_>,
    ) -> Result<Vec<Option<String>>> {
        self.bind_related_source(effects, batch, phase).await?;
        let backend = self.backend()?;
        let EffectBatch {
            worker,
            lease,
            actor,
            ref source_override,
            ..
        } = *batch;
        let current = batch.current.as_ref();
        *phase = "effect_reader";

        let authority = Authority::new(
            self,
            backend,
            worker,
            lease,
            actor,
            current,
            source_override.as_ref(),
        )?;
        let outcome = worker.admission.context.current_label()?;
        let Plan {
            mut checked,
            root_indices,
            writes,
            provisioned,
            ..
        } = authority
            .plan(
                effects,
                Review {
                    archives: &mut batch.archives,
                    rechecked: &mut batch.rechecked,
                    budget: &mut batch.read_budget,
                    relationships,
                    phase,
                },
            )
            .await?;
        let fresh = authority
            .current_revision(provisioned, &mut batch.archives, phase)
            .await?;
        let relationships = fresh.as_ref().unwrap_or(relationships);

        for write in writes {
            authority
                .validate_write(write, relationships, &mut checked, phase)
                .await?;
        }
        *phase = "write_visibility";
        append_write_observations(&mut checked);
        let outcome = authority.outcome_flow(outcome, &checked).await?;
        // Account for all results and control inputs before testing any
        // destination.
        *phase = "outcome_flow";
        worker.admission.context.include_input(&outcome)?;

        let observed = authority
            .check_routes(batch, &checked, relationships, phase)
            .await?;
        if let [effect] = effects &&
            let Some(requested) = &effect.related_resource &&
            let Some(source) = source_override.as_ref()
        {
            *phase = "related_resource_bytes";
            self.verify_related_resource_bytes(requested, actor, source)
                .await?;
        }

        authority.attest(effects, &checked, root_indices, observed, phase)
    }

    async fn bind_related_source(
        &self,
        effects: &[RequestedEffect],
        batch: &mut EffectBatch<'_>,
        phase: &mut &'static str,
    ) -> Result<()> {
        batch.source_override = if effects
            .iter()
            .any(|effect| effect.related_resource.is_some())
        {
            let [effect] = effects else {
                anyhow::bail!(RuntimeError::Invalid);
            };
            effect.subject()?;
            ensure!(
                batch.lease.targets.contains(&effect.target),
                RuntimeError::Denied
            );
            let requested = effect
                .related_resource
                .as_ref()
                .context(RuntimeError::Invalid)?;
            *phase = "related_resource";
            Some(self.admit_related_resource(requested, batch).await?)
        } else {
            None
        };

        Ok(())
    }
}

impl<'a> Authority<'a> {
    fn new(
        service: &'a GolService,
        backend: &'a Backend,
        worker: &'a Worker,
        lease: &'a Lease,
        actor: &'a Actor,
        current: &'a RemoteArchive,
        source_override: Option<&'a super::related_resource::AttachmentSource>,
    ) -> Result<Self> {
        let same_generation =
            current.generation() == lease.archive.generation();
        let pinned = if same_generation {
            ensure!(
                current.provenance().is_some_and(|provenance| {
                    provenance.source_revision.as_ref() ==
                        lease.source_revision
                }),
                "GOL source binding changed"
            );
            current
        } else {
            ensure!(lease.archive.is_live(), RemoteError::Expired);
            &lease.archive
        };
        let transfer_source = source_override.map_or(
            worker.admission.input.source_object_id.as_ref(),
            |dependent| dependent.dependency.instance_id.as_str(),
        );
        let transfer_revision = source_override
            .map_or(worker.admission.input.revision.as_ref(), |dependent| {
                dependent.dependency.revision.as_str()
            });

        Ok(Self {
            service,
            backend,
            worker,
            lease,
            actor,
            current,
            pinned,
            same_generation,
            transfer_source,
            transfer_revision,
        })
    }

    async fn current_revision(
        &self,
        provisioned: bool,
        archives: &mut BTreeMap<String, Arc<RemoteArchive>>,
        phase: &mut &'static str,
    ) -> Result<Option<DecisionProvider<'_>>> {
        // A newly provisioned instance may not exist at the initial revision.
        // Reauthorize the retained union and all proposal and effect routes
        // at one exact post-provisioning revision before minting any receipt.
        let fresh = if provisioned {
            *phase = "provisioned_revision";
            let snapshot = self
                .backend
                .provider
                .read_snapshot(&self.actor.subject_id)
                .await
                .ok_or(RuntimeError::Unavailable)?;
            self.service
                .recheck_dependencies(self.worker, archives, Some(&snapshot))
                .await?;
            Some(snapshot)
        } else {
            None
        };
        if let Some(active) = archives.get(&self.lease.ontology) {
            ensure!(
                active.generation() == self.current.generation() &&
                    active.provenance() == self.current.provenance(),
                RuntimeError::Unavailable
            );
        }

        Ok(fresh)
    }

    async fn plan(
        &self,
        effects: &'a [RequestedEffect],
        mut review: Review<'_>,
    ) -> Result<Plan<'a>> {
        let mut plan = Plan {
            checked: Vec::with_capacity(effects.len()),
            root_indices: Vec::with_capacity(effects.len()),
            writes: Vec::new(),
            provisioned: false,
            source_digest: None,
        };
        for effect in effects {
            self.plan_effect(effect, &mut plan, &mut review).await?;
        }
        Ok(plan)
    }

    async fn plan_effect(
        &self,
        effect: &'a RequestedEffect,
        plan: &mut Plan<'a>,
        review: &mut Review<'_>,
    ) -> Result<()> {
        *review.phase = "provenance";
        let BoundEffect {
            target,
            access,
            source_transfer,
            projected,
        } = self.bind_effect(effect, &mut plan.source_digest)?;
        let operation = access.route.operation;

        let receipt_flow = match self.receipt(
            effect,
            &access,
            source_transfer,
            review.budget,
        )? {
            Some(receipt) => Some(
                self.retain_receipt(effect, &target, receipt, review)
                    .await?,
            ),
            None => None,
        };
        if source_transfer {
            plan.provisioned |= self
                .backend
                .provider
                .ensure_source_instance(
                    &access.instance,
                    self.transfer_source,
                    &self.actor.subject_id,
                    &self.lease.ontology,
                )
                .await?;
        }

        self.check_native_state(effect, &target, receipt_flow.as_ref())?;
        if operation == Operation::Read &&
            receipt_flow.is_some() &&
            matches!(target, Reference::Symbol(_))
        {
            // Root access does not confer access to the consumed fields.
            match projected {
                Some(fields) => {
                    append_read_fields(&mut plan.checked, &access, fields)?
                },
                None => append_read_fields(
                    &mut plan.checked,
                    &access,
                    effect.read_fields()?,
                )?,
            }
        }

        if operation == Operation::Write {
            *review.phase = "write_instance";
            self.prepare_write(
                effect,
                &access,
                target,
                receipt_flow.as_ref(),
                plan,
            )
            .await?;
        }
        // Receipt order follows the request; later observations only
        // append.
        plan.root_indices.push(plan.checked.len());
        plan.checked.push(access);

        Ok(())
    }

    fn bind_effect<'e>(
        &self,
        effect: &'e RequestedEffect,
        source_digest: &mut Option<sha2::digest::Output<Sha256>>,
    ) -> Result<BoundEffect<impl Iterator<Item = &'e str> + use<'e>>> {
        ensure!(
            self.lease.targets.contains(&effect.target),
            "GOL target not bound"
        );
        let operation = Operation::from(effect.operation);
        let (instance_id, source_transfer) =
            self.subject(effect, source_digest)?;
        let pinned = self.pinned;
        let actor = self.actor;
        let target = resolve(pinned, &effect.target)?;
        let projected = if effect.read_fields.is_some() {
            ensure!(
                matches!(target, Reference::Symbol(_)),
                "GOL record projection requires a symbol"
            );
            Some(effect.read_fields()?)
        } else {
            None
        };
        let access = Access {
            route: Route::new(target.clone(), operation),
            instance: Instance {
                tenant: actor.tenant.clone(),
                owner: owner(&target)?.clone(),
                id: instance_id,
            },
            destination: effect.destination.parse()?,
            purpose: effect.purpose.parse()?,
        };

        Ok(BoundEffect {
            target,
            access,
            source_transfer,
            projected,
        })
    }

    fn subject(
        &self,
        effect: &RequestedEffect,
        source_digest: &mut Option<sha2::digest::Output<Sha256>>,
    ) -> Result<(Box<str>, bool)> {
        let transfer_source = self.transfer_source;
        let subject = effect.subject()?;
        let source_transfer = matches!(subject, EffectSubject::SourceTransfer);

        let instance_id = match subject {
            EffectSubject::Concrete(id) => id.into(),
            EffectSubject::SourceTransfer => {
                let digest = source_digest.get_or_insert_with(|| {
                    Sha256::digest(transfer_source.as_bytes())
                });
                source_instance_id(
                    digest,
                    &effect.target,
                    &effect.destination,
                    &effect.purpose,
                )?
            },
        };

        Ok((instance_id, source_transfer))
    }

    fn receipt(
        &self,
        effect: &RequestedEffect,
        access: &Access,
        source_transfer: bool,
        budget: &mut ReadBudget,
    ) -> Result<Option<LabelReceipt>> {
        let backend = self.backend;
        let actor = self.actor;
        let operation = access.route.operation;
        let receipt = match (&effect.receipt, &effect.proposal) {
            (Some(receipt), Some(value)) => Some(
                backend
                    .signer
                    .as_ref()
                    .context("GOL provenance unavailable")?
                    .verify_in_batch(
                        receipt,
                        &actor.tenant,
                        &access.instance.id,
                        value,
                        budget,
                    )?,
            ),
            (None, _)
                if operation == Operation::Write ||
                    (source_transfer &&
                        effect.destination != "causal_state") =>
            {
                None
            },
            _ => anyhow::bail!("GOL value provenance required"),
        };

        Ok(receipt)
    }

    async fn retain_receipt(
        &self,
        effect: &RequestedEffect,
        target: &Reference,
        mut receipt: LabelReceipt,
        review: &mut Review<'_>,
    ) -> Result<Flow> {
        let worker = self.worker;
        let lease = self.lease;
        let relationships = review.relationships;
        ensure!(&receipt.target == target, "GOL provenance target mismatch");
        let before = worker.admission.context.current_label()?;
        worker.admission.context.include_input(&receipt.flow)?;
        if worker.admission.context.current_label()? != before {
            *review.phase = "retained_dependencies";
            *review.rechecked = self
                .service
                .recheck_dependencies(
                    worker,
                    review.archives,
                    relationships.is_pinned().then_some(relationships),
                )
                .await?;
        }
        *review.phase = "receipt_dependencies";
        // Native prototypes are private to the published resolver.
        // A receipt predating producer binding cannot authorize
        // ranking.
        if effect.destination == "identity_state" {
            ensure!(
                receipt.lineage.as_ref().is_some_and(|origin| origin
                    .produced_by(
                        &lease.pipeline,
                        &lease.revision,
                        &lease.block
                    )),
                RuntimeError::Denied
            );
        }

        self.service.include_study_input(effect, &mut receipt)?;
        let mut prerequisites = self
            .receipt_dependencies(&receipt.dependencies, review)
            .await?;
        *review.phase = "provenance_budget";
        prerequisites.reads.extend(receipt.dependencies);
        drop(worker.retain_dependencies(prerequisites.reads)?);
        *review.phase = "provenance";
        Ok(receipt.flow)
    }

    async fn receipt_dependencies(
        &self,
        dependencies: &BTreeSet<Dependency>,
        review: &mut Review<'_>,
    ) -> Result<ReadSet> {
        let worker = self.worker;
        let actor = self.actor;
        let relationships = review.relationships;
        let mut prerequisites = ReadSet::default();
        for dependency in dependencies {
            if !review.rechecked.contains(dependency) {
                let dependency_label =
                    worker.admission.context.current_label()?;
                let reads = self
                    .service
                    .recheck_dependency(
                        actor,
                        &worker.admission.context,
                        &worker.current_facts(),
                        dependency,
                        review.archives,
                        relationships,
                    )
                    .await?;
                prerequisites.add(
                    reads
                        .into_iter()
                        .filter(|read| !dependencies.contains(read)),
                )?;
                if worker.admission.context.current_label()? !=
                    dependency_label
                {
                    review.rechecked.clear();
                } else {
                    review.rechecked.insert(dependency.clone());
                }
            }
        }

        Ok(prerequisites)
    }

    fn check_native_state(
        &self,
        effect: &RequestedEffect,
        target: &Reference,
        receipt_flow: Option<&Flow>,
    ) -> Result<()> {
        let worker = self.worker;
        let backend = self.backend;
        let operation = Operation::from(effect.operation);
        // Opaque cross-calculation native state cannot be reclassified by
        // a request.
        if effect.destination == "identity_state" {
            // Every persisted prototype is a concrete GOL value. Reads
            // require authenticated provenance, then the ordinary live
            // policy and IFC gates below still decide its disclosure.
            ensure!(
                operation == Operation::Write || receipt_flow.is_some(),
                "GOL identity provenance unavailable"
            );
        }
        if effect.destination == "causal_state" &&
            (!matches!(target, Reference::Symbol(_)) ||
                (operation != Operation::Write &&
                    !(operation == Operation::Read &&
                        receipt_flow.is_some())))
        {
            worker
                .admission
                .context
                .include_input(&backend.profile.shared_state_floor)?;
            anyhow::bail!("GOL causal-state provenance unavailable");
        }

        Ok(())
    }

    async fn prepare_write(
        &self,
        effect: &'a RequestedEffect,
        access: &Access,
        target: Reference,
        receipt_flow: Option<&Flow>,
        plan: &mut Plan<'a>,
    ) -> Result<()> {
        let worker = self.worker;
        let actor = self.actor;
        let pinned = self.pinned;
        let backend = self.backend;
        let lease = self.lease;
        let transfer_revision = self.transfer_revision;
        let proposal =
            effect.proposal.as_ref().context("GOL proposal required")?;
        ensure!(
            matches!(target, Reference::Symbol(_)),
            "GOL partial replacement needs authoritative state"
        );
        let prepared = snapshot::Snapshot::prepare_data(
            snapshot::SnapshotRequest {
                archive: pinned,
                access,
                actor,
                state: Arc::clone(&worker.admission.context),
                facts: &worker.current_facts(),
                authority: &backend.authority,
                context_flow: &backend.profile.context_floor,
            },
            snapshot::DataSnapshotEvidence::new(
                transfer_revision,
                receipt_flow,
            )?,
        )
        .await?;
        plan.provisioned |= backend
            .provider
            .ensure_source_instance(
                &access.instance,
                &worker.admission.input.source_object_id,
                &actor.subject_id,
                &lease.ontology,
            )
            .await?;

        plan.writes.push(PendingWrite {
            effect,
            access: access_on_route(access, access.route.clone()),
            proposal,
            target,
            prepared,
            verified: receipt_flow.is_some(),
        });
        Ok(())
    }

    async fn write_contract(
        &self,
        effect: &RequestedEffect,
        access: &Access,
        prepared: &snapshot::Snapshot<'_>,
        relationships: &DecisionProvider<'_>,
        verified: bool,
    ) -> Result<galadril_ontology::validation::Contract> {
        let same_generation = self.same_generation;
        self.pinned
            .invariant_contract_checked(access, prepared, relationships)
            .await
            .map_err(|error| match error {
                InvariantContractError::Denied(reason) => {
                    tracing::warn!(
                        event.name = "gol.worker.invariant.denied",
                        reason = ?reason,
                        write_scope = if effect.destination == "identity_state"
                            && effect.purpose == "identity_resolution" {
                            "identity_state"
                        } else {
                            "other"
                        },
                        input_receipt = if verified {
                            "verified"
                        } else {
                            "fresh"
                        },
                        reader = if same_generation {
                            "same_generation"
                        } else {
                            "pinned"
                        },
                    );
                    anyhow::Error::from(policy_failure(reason))
                },
                InvariantContractError::Archive(error) => error.into(),
            })
    }

    async fn validate_write(
        &self,
        write: PendingWrite<'_>,
        relationships: &DecisionProvider<'_>,
        checked: &mut Vec<Access>,
        phase: &mut &'static str,
    ) -> Result<()> {
        let PendingWrite {
            effect,
            access,
            proposal,
            target,
            prepared,
            verified,
        } = write;
        let pinned = self.pinned;
        let backend = self.backend;
        let worker = self.worker;
        let actor = self.actor;
        let mut prepared = prepared.at_consistency(&relationships.consistency);
        *phase = "write_invariant";
        let contract = self
            .write_contract(
                effect,
                &access,
                &prepared,
                relationships,
                verified,
            )
            .await?;
        *phase = "write_proposal_fields";
        let fields = proposal
            .as_object()
            .context("GOL record proposal required")?
            .keys()
            .map(|name| name.parse())
            .collect::<Result<BTreeSet<Name>, _>>()?;
        prepared
            .proposed_fields(pinned, &fields, owner(&target)?)
            .await?;
        *phase = "write_proposal_projection";
        let metadata_access =
            backend.metadata_access(&actor.tenant, target.clone())?;
        let metadata =
            snapshot::Snapshot::prepare(snapshot::SnapshotRequest {
                archive: pinned,
                access: &metadata_access,
                actor,
                state: Arc::clone(&worker.admission.context),
                facts: &worker.current_facts(),
                authority: &backend.authority,
                context_flow: &backend.profile.context_floor,
            })
            .await?
            .at_consistency(&relationships.consistency);
        let projection =
            metadata.projection(metadata_access, fields.clone())?;
        let pair = snapshot::Pair {
            metadata,
            data: prepared,
        };
        let options = worker_json_options();
        let mappings = galadril_registry::gol::registered_json_mappings()?;
        *phase = "write_proposal_validation";
        pinned
            .validate_proposal_for(
                &ExportRequest {
                    projection: &projection,
                    part: SchemaPart::Value,
                    options: &options,
                    mappings: &mappings,
                },
                proposal,
                &access,
                &pair,
                relationships,
                &business::Business::new(contract, proposal),
            )
            .await
            .inspect_err(|error| {
                tracing::warn!(
                    event.name = "gol.worker.write_contract.denied",
                    reason = ?error
                );
            })?;
        for field in fields {
            let field_target = galadril_ontology::FieldRef::new(
                access.instance.owner.clone(),
                field,
            );
            let field_access = access_on_route(
                &access,
                Route::new(field_target, Operation::Write),
            );
            checked.push(field_access);
        }

        Ok(())
    }

    async fn outcome_flow(
        &self,
        mut outcome: Flow,
        checked: &[Access],
    ) -> Result<Flow> {
        let pinned = self.pinned;
        let current = self.current;
        let same_generation = self.same_generation;
        // Only static labels are common to instances of the same route.
        // Every concrete access below still requires an independent decision.
        let mut routes = BTreeSet::new();
        for access in checked {
            if routes.insert(&access.route) {
                for descriptor in
                    pinned.requirements(&access.route).await?.values()
                {
                    outcome = outcome
                        .join(descriptor.flow())
                        .join(descriptor.control_flow());
                }
                if !same_generation {
                    let target = resolve(
                        current,
                        &reference_key(&access.route.target),
                    )?;
                    let route = Route::new(target, access.route.operation);
                    for descriptor in
                        current.requirements(&route).await?.values()
                    {
                        outcome = outcome
                            .join(descriptor.flow())
                            .join(descriptor.control_flow());
                    }
                }
            }
        }

        Ok(outcome)
    }

    async fn check_routes(
        &self,
        batch: &EffectBatch<'_>,
        checked: &[Access],
        relationships: &DecisionProvider<'_>,
        phase: &mut &'static str,
    ) -> Result<ReadSet> {
        let backend = self.backend;
        let pinned = self.pinned;
        let current = self.current;
        let same_generation = self.same_generation;
        let mut observed = ReadSet::default();
        for access in checked {
            observed.add(
                GolService::check_effect_policy(
                    batch,
                    backend,
                    pinned,
                    access,
                    CheckedArchive::Pinned,
                    relationships,
                    phase,
                )
                .await?,
            )?;
            if same_generation {
                continue;
            }
            // A newly published policy must also approve an already pinned
            // type reader.
            *phase = "active_snapshot";
            let current_target =
                resolve(current, &reference_key(&access.route.target))?;
            let current_owner = owner(&current_target)?.clone();
            let current_access = Access {
                route: Route::new(current_target, access.route.operation),
                instance: Instance {
                    tenant: access.instance.tenant.clone(),
                    owner: current_owner,
                    id: access.instance.id.clone(),
                },
                destination: access.destination.clone(),
                purpose: access.purpose.clone(),
            };
            observed.add(
                GolService::check_effect_policy(
                    batch,
                    backend,
                    current,
                    &current_access,
                    CheckedArchive::Active,
                    relationships,
                    phase,
                )
                .await?,
            )?;
        }

        Ok(observed)
    }

    fn attest(
        &self,
        effects: &[RequestedEffect],
        checked: &[Access],
        root_indices: Vec<usize>,
        observed: ReadSet,
        phase: &mut &'static str,
    ) -> Result<Vec<Option<String>>> {
        let worker = self.worker;
        let backend = self.backend;
        let lease = self.lease;
        let actor = self.actor;
        let pinned = self.pinned;
        *phase = "read_provenance";
        let flow = worker.admission.context.current_label()?;
        let dependencies = {
            *phase = "provenance_budget";
            let retained = worker.retain_dependencies(observed.reads)?;
            *phase = "sign_receipts";
            if !effects.iter().any(|effect| {
                Operation::from(effect.operation) == Operation::Write ||
                    effect.handoff.is_some()
            }) {
                return Ok(vec![None; effects.len()]);
            }
            retained.clone()
        };
        let lineage = worker_origin(worker, lease, actor)?;
        let generation = pinned.generation().to_string();
        issue_effect_receipts(
            backend.signer.as_ref(),
            effects,
            checked,
            root_indices,
            EffectAttestation {
                tenant: &actor.tenant,
                generation: &generation,
                source_revision: &lease.source_revision,
                flow: &flow,
                dependencies: &dependencies,
                lineage: &lineage,
            },
        )
    }
}

fn append_read_fields<'a>(
    checked: &mut Vec<Access>,
    access: &Access,
    fields: impl Iterator<Item = &'a str>,
) -> Result<()> {
    for name in fields {
        let field_target = galadril_ontology::FieldRef::new(
            access.instance.owner.clone(),
            name.parse()?,
        );
        let field_access =
            access_on_route(access, Route::new(field_target, Operation::Read));
        checked.push(field_access);
    }
    Ok(())
}

fn append_write_observations(checked: &mut Vec<Access>) {
    // Workers observe commit/error status directly. Require its read route
    // as well as its label; a blind write grant cannot authorize that
    // result.
    let observations = checked
        .iter()
        .filter(|access| access.route.operation == Operation::Write)
        .map(|access| {
            access_on_route(
                access,
                Route::new(access.route.target.clone(), Operation::Read),
            )
        })
        .collect::<Vec<_>>();
    checked.extend(observations);
}
