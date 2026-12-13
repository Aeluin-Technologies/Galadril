//! Shared primitive bindings for admitted JSON values.

use std::str::FromStr;

use serde_json::Value;

use crate::Primitive;
use crate::validation::{Error, Scalar};

/// Decode one JSON scalar in the exact domain expected by the contract.
///
/// # Errors
///
/// Rejects a wrong JSON representation, width overflow, nonfinite value or
/// unsupported domain. Canonical decimal spelling is checked separately by
/// the instance validator. Worker profiles may also admit native integers.
pub fn decode_primitive(
    value: &Value,
    primitive: Primitive,
) -> Result<Scalar<'_>, Error> {
    match primitive {
        Primitive::Bool => {
            value.as_bool().map(Scalar::Bool).ok_or(Error::TypeMismatch)
        },
        Primitive::String => scalar_text(value).map(Scalar::String),
        Primitive::Char => scalar_char(value).map(Scalar::Char),
        Primitive::I8 => decode_integer(value, Value::as_i64).map(Scalar::I8),
        Primitive::I16 => {
            decode_integer(value, Value::as_i64).map(Scalar::I16)
        },
        Primitive::I32 => {
            decode_integer(value, Value::as_i64).map(Scalar::I32)
        },
        Primitive::I64 => {
            decode_integer(value, Value::as_i64).map(Scalar::I64)
        },
        Primitive::I128 => {
            decode_integer(value, Value::as_i64).map(Scalar::I128)
        },
        Primitive::U8 => decode_integer(value, Value::as_u64).map(Scalar::U8),
        Primitive::U16 => {
            decode_integer(value, Value::as_u64).map(Scalar::U16)
        },
        Primitive::U32 => {
            decode_integer(value, Value::as_u64).map(Scalar::U32)
        },
        Primitive::U64 => {
            decode_integer(value, Value::as_u64).map(Scalar::U64)
        },
        Primitive::U128 => {
            decode_integer(value, Value::as_u64).map(Scalar::U128)
        },
        #[expect(
            clippy::cast_possible_truncation,
            reason = "The schema requires binary32 and scalar_float checks the finite range before rounding"
        )]
        Primitive::F32 => scalar_float(value, f64::from(f32::MAX))
            .map(|number| Scalar::F32(number as f32)),
        Primitive::F64 => scalar_float(value, f64::MAX).map(Scalar::F64),
        Primitive::Unit => Err(Error::Unsupported),
    }
}

/// Parse decimal strings directly at their target width to preserve 128-bit
/// values.
fn decode_integer<T, Native>(
    value: &Value,
    native: impl FnOnce(&Value) -> Option<Native>,
) -> Result<T, Error>
where
    T: FromStr + TryFrom<Native>,
{
    if let Some(text) = value.as_str() {
        return text.parse().map_err(|_| Error::TypeMismatch);
    }

    let number = native(value).ok_or(Error::TypeMismatch)?;
    T::try_from(number).map_err(|_| Error::TypeMismatch)
}

fn scalar_text(value: &Value) -> Result<&str, Error> {
    value.as_str().ok_or(Error::TypeMismatch)
}

fn scalar_char(value: &Value) -> Result<char, Error> {
    let mut chars = scalar_text(value)?.chars();
    match (chars.next(), chars.next()) {
        (Some(character), None) => Ok(character),
        _ => Err(Error::TypeMismatch),
    }
}

/// Check the target's finite bounds before the host applies IEEE-754 rounding.
fn scalar_float(value: &Value, maximum: f64) -> Result<f64, Error> {
    value
        .as_f64()
        .filter(|number| number.abs() <= maximum)
        .ok_or(Error::TypeMismatch)
}
