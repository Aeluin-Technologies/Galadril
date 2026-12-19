//! Persist row ordinals with their exact source pins, never cell contents.

use serde::Deserialize;

use super::{
    BTreeMap, BTreeSet, Definition, Result, distinct, ensure, name, plain,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct State {
    pins: BTreeMap<String, String>,
    selections: Vec<Selection>,
    collections: Vec<Collection>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
enum Mode {
    Filter,
    Highlight,
    Scope,
    Compare,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Selection {
    field: String,
    source: String,
    indices: Vec<usize>,
    #[serde(rename = "mode")]
    _mode: Mode,
    origin: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Collection {
    id: String,
    label: String,
    source: String,
    indices: Vec<usize>,
    #[serde(default)]
    dynamic: Vec<Selection>,
}

fn valid(indices: &[usize]) -> bool {
    indices.len() <= 4096 &&
        indices.iter().all(|i| *i < 4096) &&
        indices.iter().collect::<BTreeSet<_>>().len() == indices.len()
}

impl State {
    fn all(&self) -> impl Iterator<Item = &Selection> {
        self.selections
            .iter()
            .chain(self.collections.iter().flat_map(|c| &c.dynamic))
    }

    pub(super) fn check(&self, plan: &Definition) -> Result<()> {
        ensure!(
            self.pins.len() == plan.sources.len() &&
                plan.sources.iter().all(|s| self
                    .pins
                    .get(&s.id)
                    .is_some_and(|pin| pin.len() == 64 &&
                        pin.bytes().all(|b| b.is_ascii_hexdigit() &&
                            !b.is_ascii_uppercase()))),
            "Missing snapshot pins"
        );
        ensure!(
            self.selections.len() <= 32 &&
                self.collections.len() <= 16 &&
                distinct(self.collections.iter().map(|c| &c.id)),
            "Too many selections"
        );
        for c in &self.collections {
            ensure!(
                plain(&c.label, 120) &&
                    self.pins.contains_key(&c.source) &&
                    valid(&c.indices) &&
                    c.dynamic.len() <= 32,
                "Invalid collection"
            );
        }
        for s in self.all() {
            ensure!(
                name(&s.origin) &&
                    plan.field(&s.field)?.source == s.source &&
                    valid(&s.indices),
                "Invalid selection"
            );
        }
        Ok(())
    }
}

impl Definition {
    /// Return whether every persisted ordinal still denotes its original row.
    pub fn current_state(
        &self,
        live: &BTreeMap<String, (String, usize)>,
    ) -> bool {
        let Some(state) = &self.state else {
            return true;
        };
        let within = |id: &str, indices: &[usize]| {
            live.get(id)
                .is_some_and(|(_, count)| indices.iter().all(|i| i < count))
        };
        state.pins.iter().all(|(id, pin)| {
            live.get(id).is_some_and(|(current, _)| current == pin)
        }) && state
            .collections
            .iter()
            .all(|c| within(&c.source, &c.indices)) &&
            state.all().all(|s| within(&s.source, &s.indices))
    }
}
