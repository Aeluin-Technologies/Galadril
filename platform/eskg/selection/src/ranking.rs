use eskg_associative::{Channel, Mass, Status, recall};
use eskg_core::{Cancellation, Error, Influence, InfluenceKind, Ref};
use knowledge_contracts::{
    Admitted, Context, Owner, Purpose, Refused, Site, calculate,
};

use crate::PROFILE;
use crate::budget::{Guard, profile};
use crate::projection::{Input, project};

/// Private output tied to the immutable admitted roster. The host must
/// stage only approved output fields, preserve the complete private
/// manifest and fence any later handoff against all contributors.
pub struct Selection {
    status: Status,
    step: u32,
    residual: Option<f64>,
    passages: Vec<(Ref, Mass)>,
    influences: Vec<Influence>,
}

impl Selection {
    /// Every eligible occurrence, including zero scores on successful runs.
    pub fn passages(&self) -> impl Iterator<Item = (&Ref, Mass)> {
        self.passages.iter().map(|(id, mass)| (id, *mass))
    }

    /// Each influence site resolves to its exact position in the roster.
    pub fn influences(&self) -> &[Influence] {
        &self.influences
    }

    /// Empirical stopping reason or explicit abstention.
    pub fn status(&self) -> Status {
        self.status
    }

    /// Number of completed propagation updates.
    pub fn step(&self) -> u32 {
        self.step
    }

    /// L1 residual of the finite iterate, absent for empty seeds.
    pub fn residual(&self) -> Option<f64> {
        self.residual
    }
}

/// Run once inside a trusted knowledge-contract calculation. All role,
/// mapping and authorization decisions must cover the exact site payload.
/// The owner must use a selection-specific cut and isolate denied ingress
/// work. Never pass a readable superset as the authenticated manifest.
///
/// # Errors
/// Any malformed site, missing binding, limit violation or cancellation
/// terminates the entire attempt. Map internal diagnostics to a uniform
/// refusal at the owner boundary. This function performs no external effect.
pub fn select(
    owner: impl Owner<Input>,
    context: &Context,
    proposal: &[Site<Input>],
    caller: &dyn Cancellation,
) -> Result<Selection, Refused> {
    calculate(owner, context, proposal, |admitted| {
        stage(admitted, caller).map_err(|_| Refused)
    })
}

fn stage(
    admission: &Admitted<'_, Input>,
    caller: &dyn Cancellation,
) -> Result<Selection, Error> {
    let limits = admission.limits();
    let guard = Guard::new(caller, limits);
    guard.check()?;
    if admission.purpose() != Purpose::Ranking ||
        admission.context().profile.as_str() != PROFILE
    {
        return Err(Error::Scope);
    }
    let sites = admission.sites();
    let config = profile(sites.len(), limits)?;
    crate::budget::endpoints(sites, limits)?;
    let view = project(admission)?;
    let channels = [Channel {
        hits: &view.hits,
        coefficient: 1.,
        cap: 64,
        offset: 1.,
    }];
    let result = recall(
        &view.graph,
        &view.links,
        &channels,
        &view.consumer,
        config,
        &guard,
    )?;
    guard.check()?;
    let passages = result
        .passages()
        .map(|(id, mass)| (id.clone(), mass))
        .collect();
    let influences = sites
        .iter()
        .map(|site| Influence {
            input: site.payload.dependency().clone(),
            consumer: view.consumer.clone(),
            kind: InfluenceKind::Associative,
            site: site.position,
            group: 0,
            occurrence: site.position,
        })
        .collect();
    guard.check()?;
    Ok(Selection {
        status: result.status,
        step: result.step,
        residual: result.residual,
        passages,
        influences,
    })
}
