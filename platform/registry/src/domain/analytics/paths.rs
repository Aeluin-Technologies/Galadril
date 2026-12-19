//! Drill paths preserve one grain. Joins must cross compatible grains.

use anyhow::{Context, Result, ensure};

use super::{
    Cardinality, Definition, Hierarchy, Kind, Relation, distinct, plain,
};

impl Hierarchy {
    pub(super) fn check(&self, definition: &Definition) -> Result<()> {
        ensure!(
            plain(&self.label, 120) &&
                (2..=8).contains(&self.levels.len()) &&
                distinct(self.levels.iter()),
            "Invalid hierarchy"
        );
        let root =
            definition.field(self.levels.first().context("Missing root")?)?;
        for id in &self.levels {
            ensure!(
                definition.field(id)?.source == root.source,
                "Mixed hierarchy grains"
            );
        }
        Ok(())
    }
}

impl Relation {
    pub(super) fn check(&self, definition: &Definition) -> Result<()> {
        let from = definition.field(&self.from)?;
        let to = definition.field(&self.to)?;
        let reference = matches!(
            (&from.kind, &to.kind),
            (Kind::Text, Kind::Relation) | (Kind::Relation, Kind::Text)
        );
        ensure!(
            from.source != to.source &&
                (from.kind == to.kind || reference) &&
                from.unit == to.unit,
            "Incompatible join"
        );
        ensure!(
            self.cardinality == Cardinality::ManyToMany ||
                (!to.many && !from.many),
            "Invalid join cardinality"
        );
        Ok(())
    }
}
