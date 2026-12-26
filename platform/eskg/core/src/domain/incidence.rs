use crate::{Error, Key, Ref, Stable};

/// Declared addressing semantics of an incidence.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Address {
    /// Immutable historical citation.
    Exact(Ref),
    /// Current head at a pinned recording cut.
    AtCut(Stable),
}
impl Address {
    /// Underlying line, independent of resolution.
    pub fn stable(&self) -> &Stable {
        match self {
            Self::Exact(r) => r.stable(),
            Self::AtCut(s) => s,
        }
    }
}

/// An original address-valued role before resolution.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct RoleOccurrence {
    role: Key,
    ordinal: u32,
    address: Address,
}
impl RoleOccurrence {
    /// Preserve the original term and occurrence index.
    ///
    /// # Errors
    /// Rejects invalid role identifiers.
    pub fn new(
        role: &str,
        ordinal: u32,
        address: Address,
    ) -> Result<Self, Error> {
        Ok(Self {
            role: Key::new(role)?,
            ordinal,
            address,
        })
    }

    /// Declared role key.
    pub fn role(&self) -> &str {
        self.role.as_str()
    }

    /// Zero-based occurrence within a role.
    pub fn ordinal(&self) -> u32 {
        self.ordinal
    }

    /// Original term.
    pub fn address(&self) -> &Address {
        &self.address
    }
}
