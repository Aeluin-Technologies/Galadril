//! Operator-approved, non-secret installation inputs and exact dependencies.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Result, ensure};
use serde::de::{Error as _, MapAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};

use crate::domain::capabilities::{
    valid_capability_id, valid_capability_version,
};
use crate::domain::frontend::plain_text;

const MAX_ITEMS: usize = 16;
const MAX_VALUES_BYTES: usize = 8 * 1024;
const INTEGER_LIMIT: std::ops::RangeInclusive<i64> = -1_000_000..=1_000_000;

/// The exact non-secret inputs and declared effects of installing a release.
#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct InstallationSchema {
    version: u8,
    inputs: Vec<Input>,
    dependencies: Vec<Dependency>,
    outputs: Vec<String>,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Input {
    id: String,
    label: String,
    required: bool,
    #[serde(rename = "type")]
    kind: InputKind,
    #[serde(
        default,
        deserialize_with = "non_null",
        skip_serializing_if = "Option::is_none"
    )]
    min: Option<i64>,
    #[serde(
        default,
        deserialize_with = "non_null",
        skip_serializing_if = "Option::is_none"
    )]
    max: Option<i64>,
    #[serde(
        default,
        deserialize_with = "non_null",
        skip_serializing_if = "Option::is_none"
    )]
    options: Option<Vec<String>>,
}

fn non_null<'de, D: Deserializer<'de>, V: Deserialize<'de>>(
    deserializer: D,
) -> Result<Option<V>, D::Error> {
    V::deserialize(deserializer).map(Some)
}

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum InputKind {
    Integer,
    Select,
    Boolean,
    Text,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Dependency {
    capability_id: String,
    version: String,
}

/// Bounded scalar configuration for one activation. Secrets have no field
/// type.
#[derive(Clone, Default, PartialEq, Eq, Serialize)]
#[serde(transparent)]
pub struct InstallationValues(BTreeMap<String, Scalar>);

impl std::fmt::Debug for InstallationValues {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter
            .debug_struct("InstallationValues")
            .field("count", &self.0.len())
            .finish_non_exhaustive()
    }
}

impl<'de> Deserialize<'de> for InstallationValues {
    fn deserialize<D: Deserializer<'de>>(
        deserializer: D,
    ) -> Result<Self, D::Error> {
        deserializer.deserialize_map(InstallationVisitor)
    }
}

struct InstallationVisitor;

impl<'de> Visitor<'de> for InstallationVisitor {
    type Value = InstallationValues;

    fn expecting(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter
            .write_str("a bounded object with distinct installation input IDs")
    }

    fn visit_map<A: MapAccess<'de>>(
        self,
        mut source: A,
    ) -> Result<Self::Value, A::Error> {
        let mut values = BTreeMap::new();
        while let Some((id, value)) = source.next_entry::<String, Scalar>()? {
            if values.len() >= MAX_ITEMS || values.insert(id, value).is_some()
            {
                return Err(A::Error::custom(
                    "Repeated or excessive installation inputs",
                ));
            }
        }
        Ok(InstallationValues(values))
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(untagged)]
enum Scalar {
    Boolean(bool),
    Integer(i64),
    Text(String),
}

impl InstallationSchema {
    pub(crate) fn validate(&self) -> Result<()> {
        ensure!(
            self.version == 1 &&
                self.inputs.len() <= MAX_ITEMS &&
                self.dependencies.len() <= MAX_ITEMS &&
                self.outputs.len() <= MAX_ITEMS &&
                !(self.inputs.is_empty() &&
                    self.dependencies.is_empty() &&
                    self.outputs.is_empty()),
            "Invalid installation schema version or size"
        );
        let mut ids = BTreeSet::new();
        for input in &self.inputs {
            ensure!(
                valid_input_id(&input.id) &&
                    ids.insert(input.id.as_str()) &&
                    plain_text(&input.label, 128, false) &&
                    input.valid_constraints(),
                "Invalid installation input schema"
            );
        }
        let mut dependencies = BTreeSet::new();
        for dependency in &self.dependencies {
            ensure!(
                valid_capability_id(&dependency.capability_id) &&
                    dependencies.insert(dependency.capability_id.as_str()) &&
                    valid_capability_version(&dependency.version),
                "Invalid installation dependency"
            );
        }
        ensure!(
            self.outputs.iter().all(|text| plain_text(text, 256, false)),
            "Invalid installation output"
        );
        Ok(())
    }

    pub(crate) fn dependencies(&self) -> impl Iterator<Item = (&str, &str)> {
        self.dependencies.iter().map(|dependency| {
            (
                dependency.capability_id.as_str(),
                dependency.version.as_str(),
            )
        })
    }

    /// Validate a complete replacement input object against this exact schema.
    ///
    /// # Errors
    ///
    /// Returns an error for unsupported, invalid, or missing required values.
    pub fn validate_values(
        &self,
        document: &str,
    ) -> Result<InstallationValues> {
        let values = InstallationValues::parse(document)?;
        self.verify_values(&values)?;
        Ok(values)
    }

    pub(crate) fn verify_values(
        &self,
        values: &InstallationValues,
    ) -> Result<()> {
        values.validate()?;
        ensure!(
            values
                .0
                .keys()
                .all(|id| self.inputs.iter().any(|input| input.id == *id)),
            "Unknown installation input"
        );
        for input in &self.inputs {
            ensure!(
                values
                    .0
                    .get(&input.id)
                    .map_or(!input.required, |value| input.accepts(value)),
                "Invalid or missing required installation input"
            );
        }
        Ok(())
    }
}

impl InstallationValues {
    /// Parse a bounded JSON object of non-secret scalar configuration.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid identifiers, values, or document size.
    pub fn parse(document: &str) -> Result<Self> {
        ensure!(
            document.len() <= MAX_VALUES_BYTES,
            "Oversized installation parameters"
        );
        let values: Self = serde_json::from_str(document)
            .map_err(|_| anyhow::anyhow!("Invalid installation parameters"))?;
        values.validate()?;
        Ok(values)
    }

    /// Report whether the request contained any installation input.
    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    fn validate(&self) -> Result<()> {
        ensure!(
            self.0.len() <= MAX_ITEMS &&
                self.0.iter().all(|(id, value)| {
                    valid_input_id(id) &&
                        match value {
                            Scalar::Boolean(_) => true,
                            Scalar::Text(text) => plain_text(text, 128, false),
                            Scalar::Integer(number) => {
                                INTEGER_LIMIT.contains(number)
                            },
                        }
                }),
            "Invalid installation parameters"
        );
        Ok(())
    }
}

impl Input {
    fn valid_constraints(&self) -> bool {
        match self.kind {
            InputKind::Integer => {
                self.options.is_none() &&
                    self.min.zip(self.max).is_some_and(|(min, max)| {
                        INTEGER_LIMIT.contains(&min) &&
                            INTEGER_LIMIT.contains(&max) &&
                            min <= max
                    })
            },
            InputKind::Select => {
                self.min.is_none() &&
                    self.max.is_none() &&
                    self.options.as_ref().is_some_and(|options| {
                        let mut unique = BTreeSet::new();
                        (2..=MAX_ITEMS).contains(&options.len()) &&
                            options.iter().all(|option| {
                                plain_text(option, 64, false) &&
                                    unique.insert(option.as_str())
                            })
                    })
            },
            InputKind::Boolean | InputKind::Text => {
                self.min.is_none() &&
                    self.max.is_none() &&
                    self.options.is_none()
            },
        }
    }

    fn accepts(&self, value: &Scalar) -> bool {
        match (self.kind, value) {
            (InputKind::Boolean, Scalar::Boolean(_)) |
            (InputKind::Text, Scalar::Text(_)) => true,
            (InputKind::Integer, Scalar::Integer(value)) => self
                .min
                .zip(self.max)
                .is_some_and(|(min, max)| (min..=max).contains(value)),
            (InputKind::Select, Scalar::Text(value)) => self
                .options
                .as_ref()
                .is_some_and(|options| options.contains(value)),
            _ => false,
        }
    }
}

fn valid_input_id(id: &str) -> bool {
    id.len() <= 48 &&
        id.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        id.bytes().all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_'
        }) &&
        !matches!(
            id,
            "constructor" |
                "prototype" |
                "activation_revision" |
                "activationrevision" |
                "capability" |
                "capability_id" |
                "capabilityid" |
                "issuer" |
                "operation" |
                "revision" |
                "tenant" |
                "tenant_id" |
                "tenantid" |
                "user" |
                "user_id" |
                "userid" |
                "version"
        ) &&
        ![
            "password",
            "passwd",
            "passphrase",
            "token",
            "secret",
            "credential",
            "api_key",
            "apikey",
            "private_key",
            "privatekey",
            "oauth",
        ]
        .iter()
        .any(|fragment| id.contains(fragment))
}
