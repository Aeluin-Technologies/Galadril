//! Registry-pinned native filter conditions.

use serde::Deserialize;
use serde_json::{Map, Value};
use thiserror::Error;

#[path = "worker_service_casefold_data.rs"]
mod casefold_data;

const FILTER_CHARACTER_LIMIT: usize = 65_536;
const GOL_PARAMETERS: &[&str] = &[
    "gol_transfer_symbol_key",
    "gol_state_symbol_key",
    "gol_derived_symbol_key",
    "gol_required_symbols",
    "gol_allowed_kinds",
];

#[derive(Debug, Error)]
#[error("invalid published native filter")]
pub(super) struct InvalidFilter;

pub(super) struct Filter {
    conditions: Vec<Condition>,
}

impl Filter {
    pub(super) fn compile(
        parameters: &Map<String, Value>,
    ) -> Result<Self, InvalidFilter> {
        let options = parameters
            .iter()
            .filter(|(key, _)| !GOL_PARAMETERS.contains(&key.as_str()))
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect();

        let options: Options = serde_json::from_value(Value::Object(options))
            .map_err(|_| InvalidFilter)?;
        if !(1..=16).contains(&options.conditions.len()) ||
            !valid_length(&options.match_branch, 128) ||
            !valid_length(&options.default_branch, 128)
        {
            return Err(InvalidFilter);
        }

        let conditions = options
            .conditions
            .into_iter()
            .map(Condition::try_from)
            .collect::<Result<_, _>>()?;
        Ok(Self { conditions })
    }

    pub(super) fn matches(&self, payload: &Map<String, Value>) -> bool {
        let Some(raw) = payload
            .get("record")
            .and_then(|record| record.get("raw_payload"))
            .and_then(Value::as_object)
        else {
            return false;
        };

        self.conditions.iter().all(|condition| {
            let value = match condition.field {
                Field::Body => raw.get("content"),
                Field::Recipient => metadata(raw, "recipients"),
                Field::Account => metadata(raw, "account_id"),
                Field::Sender => metadata(raw, "sender"),
                Field::Subject => metadata(raw, "subject"),
            };
            condition.matches(value)
        })
    }
}

fn metadata<'a>(raw: &'a Map<String, Value>, key: &str) -> Option<&'a Value> {
    raw.get("metadata")?.as_object()?.get(key)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Options {
    #[serde(rename = "mode", default)]
    _mode: Mode,
    conditions: Vec<ConditionInput>,
    #[serde(default = "match_branch")]
    match_branch: String,
    #[serde(default = "default_branch")]
    default_branch: String,
}

fn match_branch() -> String {
    "match".to_owned()
}

fn default_branch() -> String {
    "other".to_owned()
}

#[derive(Default, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Mode {
    Route,
    #[default]
    Filter,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ConditionInput {
    field: Field,
    operator: Operator,
    value: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Field {
    Sender,
    Recipient,
    Subject,
    Body,
    Account,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Operator {
    Equals,
    Contains,
    StartsWith,
    NotEquals,
}

struct Condition {
    field: Field,
    operator: Operator,
    casefolded: String,
}

impl TryFrom<ConditionInput> for Condition {
    type Error = InvalidFilter;

    fn try_from(input: ConditionInput) -> Result<Self, Self::Error> {
        if !valid_length(&input.value, 2_048) ||
            input.value.chars().all(|ch| {
                ch.is_whitespace() || matches!(ch, '\u{001c}'..='\u{001f}')
            })
        {
            return Err(InvalidFilter);
        }

        Ok(Self {
            field: input.field,
            operator: input.operator,
            casefolded: casefold(&input.value, 2_048),
        })
    }
}

fn valid_length(value: &str, max: usize) -> bool {
    !value.is_empty() && value.chars().take(max + 1).count() <= max
}

impl Condition {
    fn matches(&self, value: Option<&Value>) -> bool {
        let matched = match value {
            Some(Value::String(value)) => self.matches_candidate(value),
            Some(Value::Array(values)) if !values.is_empty() => {
                let mut matched = false;
                for value in values {
                    let Some(value) = value.as_str() else {
                        return false;
                    };
                    if !matched {
                        matched = self.matches_candidate(value);
                    }
                }
                matched
            },
            _ => return false,
        };

        matched != matches!(self.operator, Operator::NotEquals)
    }

    fn matches_candidate(&self, value: &str) -> bool {
        let folded = casefold(value, FILTER_CHARACTER_LIMIT);
        match self.operator {
            Operator::Equals | Operator::NotEquals => {
                folded == self.casefolded
            },
            Operator::Contains => folded.contains(&self.casefolded),
            Operator::StartsWith => folded.starts_with(&self.casefolded),
        }
    }
}

fn casefold(value: &str, max: usize) -> String {
    let mut folded = String::with_capacity(value.len().min(max));
    for ch in value.chars().take(max) {
        push_folded(&mut folded, ch);
    }
    folded
}

fn push_folded(output: &mut String, ch: char) {
    if ch.is_ascii() {
        output.push(ch.to_ascii_lowercase());
        return;
    }

    let code = u32::from(ch);
    if let Ok(index) =
        casefold_data::EXPANSIONS.binary_search_by_key(&code, |(key, _)| *key) &&
        let Some((_, replacement)) = casefold_data::EXPANSIONS.get(index)
    {
        output.push_str(replacement);
        return;
    }

    let position =
        casefold_data::SIMPLE.partition_point(|(_, end, _, _)| *end < code);
    let mapped = casefold_data::SIMPLE
        .get(position)
        .and_then(|&(first, _, stride, delta)| {
            let offset = code.checked_sub(first)?;
            offset.is_multiple_of(stride).then_some(delta)
        })
        .and_then(|delta| code.checked_add_signed(delta))
        .and_then(char::from_u32);
    output.push(mapped.unwrap_or(ch));
}

#[cfg(test)]
#[path = "worker_service_native_tests.rs"]
mod tests;
