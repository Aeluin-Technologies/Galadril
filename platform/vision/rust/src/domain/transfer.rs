//! Validated selector and source identity for a GOL transfer.

#[derive(thiserror::Error, Debug)]
#[error("invalid GOL transfer selector")]
pub(crate) struct InvalidSelector;

#[derive(serde::Serialize)]
#[serde(transparent)]
pub(crate) struct TransferSelector(Box<str>);

impl TransferSelector {
    pub(crate) fn parse(value: &str) -> Result<Self, InvalidSelector> {
        if valid_selector(value) {
            Ok(Self(value.into()))
        } else {
            Err(InvalidSelector)
        }
    }

    pub(crate) fn as_str(&self) -> &str {
        &self.0
    }
}

pub(crate) fn valid_selector(value: &str) -> bool {
    fn identifier(part: &str) -> bool {
        part.as_bytes()
            .first()
            .is_some_and(|byte| byte.is_ascii_alphabetic() || *byte == b'_') &&
            part.bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
    }

    value.len() <= 512 &&
        value.split_once("::").is_some_and(|(module, symbol)| {
            module.split('.').all(identifier) &&
                symbol.split('.').all(identifier) &&
                symbol.split('.').count() <= 2
        })
}
