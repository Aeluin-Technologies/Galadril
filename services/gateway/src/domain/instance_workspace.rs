//! A workspace selector never names another user or grants access.
use anyhow::{Result, ensure};
use uuid::Uuid;

/// A personal namespace or an explicitly selected IAM project.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum Workspace {
    Personal(Uuid),
    Project(Uuid),
}

impl Workspace {
    /// Accept only canonical, non-nil workspace keys.
    ///
    /// # Errors
    ///
    /// Rejects aliases, unknown namespace tags and malformed UUIDs.
    pub(crate) fn parse(value: &str) -> Result<Self> {
        let project = value.strip_prefix("project:");
        let raw = project.unwrap_or(value);
        let id = Uuid::parse_str(raw)?;
        ensure!(!id.is_nil() && id.to_string() == raw, "Invalid workspace");
        Ok(if project.is_some() {
            Self::Project(id)
        } else {
            Self::Personal(id)
        })
    }

    pub(crate) fn id(self) -> Uuid {
        match self {
            Self::Personal(id) | Self::Project(id) => id,
        }
    }

    /// The ledger namespace is stable across changes in project membership.
    ///
    /// # Errors
    ///
    /// Rejects principals colliding with the reserved project namespace.
    pub(crate) fn owner(self, user: &str) -> Result<String> {
        ensure!(
            !user.is_empty() && !user.starts_with("project:"),
            "Invalid user"
        );
        Ok(match self {
            Self::Personal(_) => user.to_owned(),
            Self::Project(id) => format!("project:{id}"),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn project_and_personal_namespaces_are_disjoint() -> Result<()> {
        for bit in 0..128 {
            let id = Uuid::from_u128(1_u128 << bit);
            let personal = Workspace::parse(&id.to_string())?;
            let selector = format!("project:{id}");
            let project = Workspace::parse(&selector)?;
            assert_eq!(personal.id(), project.id());
            assert_ne!(personal.owner("a")?, personal.owner("b")?);
            assert_eq!(project.owner("a")?, project.owner("b")?);
            assert_ne!(personal.owner("a")?, project.owner("a")?);
            assert!(personal.owner(&selector).is_err());
            for invalid in [
                format!("project:{selector}"),
                format!("project:{}", id.simple()),
                format!("user:{id}"),
                format!("project:{}", Uuid::nil()),
            ] {
                assert!(Workspace::parse(&invalid).is_err());
            }
        }
        Ok(())
    }
}
