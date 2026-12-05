//! Registry-published GOL requirements for scientific dispatch.

use std::collections::BTreeSet;

use serde::Deserialize;
use serde_json::{Map, Value};

use super::{GolError, Symbol, valid_selector};

const EFFECT_SELECTORS: [&str; 8] = [
    "gol_state_symbol_key",
    "gol_derived_symbol_key",
    "gol_transfer_symbol_key",
    "gol_symbol_key",
    "gol_event_symbol_key",
    "gol_edge_symbol_key",
    "gol_entity_state_symbol_key",
    "gol_embedding_symbol_key",
];

/// Exact symbol requirements read from an immutable Registry block.
pub struct GolExecutionContract {
    selectors: BTreeSet<Box<str>>,
    allowed_kinds: BTreeSet<SymbolKind>,
}

impl GolExecutionContract {
    /// Compiles Registry-owned block parameters into a runtime contract.
    ///
    /// An absent or empty allowed-kind list accepts every supported Gateway
    /// kind. Each declared effect selector also requires a projected symbol.
    ///
    /// # Errors
    ///
    /// Rejects legacy ontology parameters, invalid kind lists and invalid
    /// GOL symbol selectors.
    pub fn from_parameters(
        parameters: &Map<String, Value>,
    ) -> Result<Self, GolError> {
        if parameters.keys().any(|key| key.starts_with("ontology_")) {
            return Err(GolError::Invalid);
        }

        let mut selectors = BTreeSet::new();
        if let Some(value) = parameters.get("gol_required_symbols") {
            let array = bounded_list(value)?;
            for item in array {
                let selector = item.as_str().ok_or(GolError::Invalid)?;
                insert_selector(&mut selectors, selector)?;
            }
        }
        for key in EFFECT_SELECTORS {
            if let Some(value) =
                parameters.get(key).filter(|value| !value.is_null())
            {
                let selector = value.as_str().ok_or(GolError::Invalid)?;
                insert_selector(&mut selectors, selector)?;
            }
        }

        let allowed_kinds = match parameters.get("gol_allowed_kinds") {
            None | Some(Value::Null) => BTreeSet::new(),
            Some(value) => bounded_list(value)?
                .iter()
                .map(|value| {
                    SymbolKind::deserialize(value)
                        .map_err(|_| GolError::Invalid)
                })
                .collect::<Result<_, _>>()?,
        };

        Ok(Self {
            selectors,
            allowed_kinds,
        })
    }

    pub(super) fn check(&self, symbols: &[Symbol]) -> Result<(), GolError> {
        if self.selectors.iter().any(|selector| {
            !symbols.iter().any(|symbol| symbol.key == selector.as_ref())
        }) || (!self.allowed_kinds.is_empty() &&
            symbols
                .iter()
                .any(|symbol| !self.allowed_kinds.contains(&symbol.kind)))
        {
            return Err(GolError::Denied);
        }

        Ok(())
    }
}

fn bounded_list(value: &Value) -> Result<&[Value], GolError> {
    let list = value.as_array().ok_or(GolError::Invalid)?;
    if list.len() > 1024 {
        return Err(GolError::Invalid);
    }

    Ok(list)
}

fn insert_selector(
    target: &mut BTreeSet<Box<str>>,
    value: &str,
) -> Result<(), GolError> {
    if !valid_selector(value) {
        return Err(GolError::Invalid);
    }

    target.insert(value.into());
    Ok(())
}

#[derive(Clone, Copy, Deserialize, Eq, Ord, PartialEq, PartialOrd)]
#[serde(rename_all = "snake_case")]
pub(super) enum SymbolKind {
    Entity,
    Relation,
    Field,
    Attribute,
    Struct,
    Enum,
    Type,
    Invariant,
    Derive,
    View,
    Action,
}
