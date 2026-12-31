//! Immutable comparison data for a dedicated, non-executable Studio page.

use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use super::vocabulary::{unique_identifiers, valid_label};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Text {
    en: String,
    fr: String,
}

impl Text {
    fn valid(&self) -> bool {
        [&self.en, &self.fr].into_iter().all(|text| {
            valid_label(text, 2048) &&
                !text.to_ascii_lowercase().contains("mailto:") &&
                !text.chars().any(|ch| {
                    matches!(
                        ch,
                        '\u{061c}' |
                            '\u{200e}' |
                            '\u{200f}' |
                            '\u{202a}'..='\u{202e}' |
                            '\u{2066}'..='\u{2069}'
                    )
                })
        })
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Run {
    id: String,
    name: Text,
    note: Text,
    values: Vec<serde_json::Number>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Detail {
    name: Text,
    values: Vec<Text>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Study {
    id: String,
    title: Text,
    context: Text,
    assumptions: Text,
    uncertainty: Text,
    source: Text,
    unit: Text,
    periods: Vec<String>,
    runs: Vec<Run>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    details: Vec<Detail>,
    #[serde(skip_serializing_if = "Option::is_none")]
    linear: Option<bool>,
}

impl Study {
    pub(super) fn valid_page(studies: &[Self]) -> bool {
        studies.len() <= 24 &&
            unique_identifiers(
                studies.iter().map(|study| study.id.as_str()),
            ) &&
            studies.iter().all(Self::valid)
    }

    fn valid(&self) -> bool {
        let mut periods = BTreeSet::new();
        [
            &self.title,
            &self.context,
            &self.assumptions,
            &self.uncertainty,
            &self.source,
            &self.unit,
        ]
        .into_iter()
        .all(Text::valid) &&
            (1..=64).contains(&self.periods.len()) &&
            self.periods.iter().all(|period| {
                (1..=32).contains(&period.len()) &&
                    period.bytes().all(|byte| {
                        byte.is_ascii_alphanumeric() ||
                            b"+._/-".contains(&byte)
                    }) &&
                    periods.insert(period)
            }) &&
            (1..=12).contains(&self.runs.len()) &&
            unique_identifiers(self.runs.iter().map(|run| run.id.as_str())) &&
            self.runs.iter().all(|run| {
                run.name.valid() &&
                    run.note.valid() &&
                    run.values.len() == self.periods.len() &&
                    run.values.iter().all(|value| {
                        value
                            .as_f64()
                            .is_some_and(|number| number.abs() <= 1e12)
                    })
            }) &&
            self.details.len() <= 16 &&
            self.details.iter().all(|detail| {
                detail.name.valid() &&
                    detail.values.len() == self.runs.len() &&
                    detail.values.iter().all(Text::valid)
            })
    }
}
