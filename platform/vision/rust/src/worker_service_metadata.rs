//! Typed scalar matching for Registry-published metadata routes.

use serde_json::{Map, Number, Value};
use thiserror::Error;

use super::business_parameters;

#[derive(Debug, Error)]
#[error("invalid published metadata route")]
pub(super) struct InvalidMetadata;

pub(super) struct Metadata {
    conditions: Vec<(Vec<Box<str>>, Scalar)>,
    matched: Box<str>,
    fallback: Box<str>,
}

impl Metadata {
    pub(super) fn compile(
        parameters: &Map<String, Value>,
    ) -> Result<Self, InvalidMetadata> {
        if business_parameters(parameters).any(|(name, _)| {
            !matches!(
                name.as_str(),
                "conditions" | "match_branch" | "default_branch"
            )
        }) {
            return Err(InvalidMetadata);
        }

        let conditions = parameters
            .get("conditions")
            .and_then(Value::as_object)
            .filter(|conditions| (1..=16).contains(&conditions.len()))
            .ok_or(InvalidMetadata)?;
        let conditions = conditions
            .iter()
            .map(|(path, value)| {
                let path = path.split('.').map(Box::from).collect();
                let expected = Scalar::compile(value)?;
                Ok((path, expected))
            })
            .collect::<Result<_, _>>()?;

        Ok(Self {
            conditions,
            matched: label(parameters, "match_branch")?.into(),
            fallback: label(parameters, "default_branch")?.into(),
        })
    }

    pub(super) fn labels(&self) -> [&str; 2] {
        [&self.matched, &self.fallback]
    }

    pub(super) fn branch(&self, payload: &Map<String, Value>) -> &str {
        let matched = self.conditions.iter().all(|(path, expected)| {
            value_at(payload, path)
                .is_some_and(|value| expected.matches(value))
        });
        if matched {
            &self.matched
        } else {
            &self.fallback
        }
    }
}

fn label<'a>(
    parameters: &'a Map<String, Value>,
    key: &str,
) -> Result<&'a str, InvalidMetadata> {
    parameters
        .get(key)
        .and_then(Value::as_str)
        .filter(|value| (1..=128).contains(&value.chars().take(129).count()))
        .ok_or(InvalidMetadata)
}

fn value_at<'a>(
    payload: &'a Map<String, Value>,
    path: &[Box<str>],
) -> Option<&'a Value> {
    let (first, rest) = path.split_first()?;
    rest.iter()
        .try_fold(payload.get(first.as_ref())?, |value, key| {
            value.as_object()?.get(key.as_ref())
        })
}

enum Scalar {
    Text(Box<str>),
    Boolean(bool),
    Integer(Box<str>),
    Float(f64),
    Null,
}

impl Scalar {
    fn compile(value: &Value) -> Result<Self, InvalidMetadata> {
        match value {
            Value::String(value) => Ok(Self::Text(value.as_str().into())),
            Value::Bool(value) => Ok(Self::Boolean(*value)),
            Value::Null => Ok(Self::Null),
            Value::Number(value) if is_float(value) => value
                .as_str()
                .parse()
                .map(Self::Float)
                .map_err(|_| InvalidMetadata),
            Value::Number(value) => Ok(Self::Integer(integer(value).into())),
            _ => Err(InvalidMetadata),
        }
    }

    fn matches(&self, value: &Value) -> bool {
        match (self, value) {
            (Self::Text(expected), Value::String(actual)) => {
                expected.as_ref() == actual
            },
            (Self::Boolean(expected), Value::Bool(actual)) => {
                expected == actual
            },
            (Self::Integer(expected), Value::Number(actual))
                if !is_float(actual) =>
            {
                expected.as_ref() == integer(actual)
            },
            (Self::Float(expected), Value::Number(actual))
                if is_float(actual) =>
            {
                actual
                    .as_str()
                    .parse::<f64>()
                    .is_ok_and(|actual| *expected == actual)
            },
            (Self::Null, Value::Null) => true,
            _ => false,
        }
    }
}

fn is_float(value: &Number) -> bool {
    value.as_str().contains(['.', 'e', 'E'])
}

fn integer(value: &Number) -> &str {
    // JSON's integer -0 has the same Python type and value as integer 0.
    if value.as_str() == "-0" {
        "0"
    } else {
        value.as_str()
    }
}
