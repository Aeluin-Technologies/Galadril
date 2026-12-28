//! Keep role-specific guard identities alongside their opaque GOL handles.

use eskg_postgres::Commitment;
use galadril_ontology::authorization::Flow;
use galadril_ontology::connection::Connection;
use galadril_ontology::knowledge::{
    Dependency, Gate, Partition, ScientificInput, Unavailable,
};

/// Host-resolved commitment and the GOL handle created from that exact pin.
/// The owner authenticates the binding and retains the permission history.
pub struct Obligation {
    handle: Dependency,
    pin: Commitment,
    flow: Flow,
}

impl Obligation {
    /// Bind one authenticated obligation without exposing mutable handles.
    ///
    /// # Errors
    /// GOL refuses missing obligations.
    pub fn new(
        partition: Partition,
        pin: Commitment,
        flow: Flow,
    ) -> Result<Self, Unavailable> {
        Ok(Self {
            handle: Dependency::new(partition, pin, flow.clone())?,
            pin,
            flow,
        })
    }

    /// The only handle admissible in the corresponding host manifest.
    #[must_use]
    pub const fn handle(&self) -> &Dependency {
        &self.handle
    }

    pub(crate) fn audit(&self) -> (Commitment, &Flow) {
        (self.pin, &self.flow)
    }
}

/// A host-authenticated route and ordered dependencies, shared across
/// scientific roles. A separate seal is required for each result kind.
pub struct Guards<'a> {
    /// Query, selection and historical controls.
    pub control: &'a Obligation,
    /// Full ordered input dependency bindings, including conditioning rows.
    pub roots: &'a [Obligation],
    /// Verified private storage classification and release restrictions.
    pub sink: &'a Flow,
    /// Exact permitted use.
    pub route: &'a Connection,
}

impl Guards<'_> {
    pub(crate) fn gate(&self) -> Gate<'_> {
        Gate {
            control: self.control.handle(),
            sink: self.sink,
            route: self.route,
        }
    }

    pub(crate) fn matches(
        &self,
        input: &ScientificInput<'_>,
        seal: &Obligation,
    ) -> bool {
        seal.pin != self.control.pin &&
            std::ptr::eq(seal.handle(), input.seal) &&
            self.roots.len() == input.roots.len() &&
            self.roots.iter().zip(input.roots).all(|(guard, root)| {
                guard.pin != seal.pin &&
                    std::ptr::eq(guard.handle(), root.dependency)
            })
    }
}
