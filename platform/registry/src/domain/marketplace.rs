//! Bounded operator-provided Marketplace metadata and local illustrations.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::domain::frontend::{
    FrontendIcon, MAX_DESCRIPTOR_BYTES, plain_text,
};
pub use crate::domain::installation::{
    InstallationSchema, InstallationValues,
};
use crate::domain::source_schema::valid_sha256;

const MAX_ILLUSTRATIONS: usize = 8;
const MAX_ILLUSTRATION_BYTES: usize = 32 * 1024;
const MAX_ILLUSTRATION_ENCODED: usize = MAX_ILLUSTRATION_BYTES.div_ceil(3) * 4;
const MAX_IMAGE_DIMENSION: u32 = 768;

/// The release's operator-approved Marketplace card and permission disclosure.
#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct MarketplaceDescriptor {
    name: String,
    description: String,
    publisher: String,
    origin: MarketplaceOrigin,
    #[serde(skip_serializing_if = "Option::is_none")]
    icon: Option<FrontendIcon>,
    #[serde(skip_serializing_if = "Option::is_none")]
    category: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    compatibility: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    license: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    features: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    requirements: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    permissions: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    data_categories: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    destinations: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    readme: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    changelog: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    configuration_required: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    installation: Option<InstallationSchema>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    illustrations: Vec<Illustration>,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum MarketplaceOrigin {
    Official,
    ThirdParty,
    Community,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Illustration {
    sha256: String,
    alt: String,
    png: String,
}

impl MarketplaceDescriptor {
    pub(crate) fn official(&self) -> bool {
        matches!(self.origin, MarketplaceOrigin::Official)
    }

    /// Return the operator-reviewed non-secret installation schema.
    pub fn installation(&self) -> Option<&InstallationSchema> {
        self.installation.as_ref()
    }

    /// Parse operator metadata and verify all inline image bytes.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid metadata, an unverified illustration, or
    /// a document that exceeds the byte limit.
    pub fn parse(json: &str) -> Result<Self> {
        ensure!(
            json.len() <= MAX_DESCRIPTOR_BYTES,
            "Oversized Marketplace descriptor"
        );
        let metadata: Self = serde_json::from_str(json)?;
        metadata.validate()?;
        Ok(metadata)
    }

    pub(crate) fn into_json(self) -> Result<String> {
        self.validate()?;
        let json = serde_json::to_string(&self)?;
        ensure!(
            json.len() <= MAX_DESCRIPTOR_BYTES,
            "Oversized Marketplace descriptor"
        );
        Ok(json)
    }

    fn validate(&self) -> Result<()> {
        if let Some(installation) = &self.installation {
            installation.validate()?;
        }
        ensure!(
            plain_text(&self.name, 128, false) &&
                plain_text(&self.description, 2048, false) &&
                plain_text(&self.publisher, 128, false) &&
                [
                    (&self.category, 128),
                    (&self.compatibility, 256),
                    (&self.license, 128)
                ]
                .iter()
                .all(|(value, limit)| value
                    .as_deref()
                    .is_none_or(|value| plain_text(value, *limit, false))) &&
                self.readme.as_deref().is_none_or(|value| plain_text(
                    value,
                    32 * 1024,
                    true
                )),
            "Invalid Marketplace text"
        );
        for list in [
            &self.features,
            &self.requirements,
            &self.permissions,
            &self.data_categories,
            &self.destinations,
            &self.changelog,
        ] {
            ensure!(
                list.len() <= 32 &&
                    list.iter().all(|text| plain_text(text, 512, false)),
                "Invalid Marketplace list"
            );
        }
        ensure!(
            self.illustrations.len() <= MAX_ILLUSTRATIONS,
            "Too many Marketplace illustrations"
        );
        let mut digests = BTreeSet::new();
        for image in &self.illustrations {
            ensure!(
                digests.insert(image.sha256.as_str()),
                "Repeated Marketplace illustration"
            );
            image.validate()?;
        }
        Ok(())
    }
}

impl Illustration {
    fn validate(&self) -> Result<()> {
        ensure!(
            valid_sha256(&self.sha256) &&
                plain_text(&self.alt, 128, false) &&
                self.png.len() <= MAX_ILLUSTRATION_ENCODED,
            "Invalid Marketplace illustration metadata"
        );
        let bytes = STANDARD
            .decode(&self.png)
            .context("Invalid Marketplace illustration encoding")?;
        ensure!(
            bytes.len() <= MAX_ILLUSTRATION_BYTES &&
                is_bounded_png(&bytes) &&
                format!("{:x}", Sha256::digest(&bytes)) == self.sha256,
            "Invalid Marketplace illustration bytes or digest"
        );
        Ok(())
    }
}

fn is_bounded_png(bytes: &[u8]) -> bool {
    let [
        137,
        80,
        78,
        71,
        13,
        10,
        26,
        10,
        0,
        0,
        0,
        13,
        b'I',
        b'H',
        b'D',
        b'R',
        w0,
        w1,
        w2,
        w3,
        h0,
        h1,
        h2,
        h3,
        _,
        _,
        _,
        _,
        _,
        _,
        _,
        _,
        _,
        ..,
    ] = bytes
    else {
        return false;
    };
    let width = u32::from_be_bytes([*w0, *w1, *w2, *w3]);
    let height = u32::from_be_bytes([*h0, *h1, *h2, *h3]);
    if !(1..=MAX_IMAGE_DIMENSION).contains(&width) ||
        !(1..=MAX_IMAGE_DIMENSION).contains(&height)
    {
        return false;
    }

    let Some(mut chunks) = bytes.get(33..) else {
        return false;
    };
    let mut image_data = false;
    while let [n0, n1, n2, n3, a, b, c, d, ..] = chunks {
        let Ok(length) =
            usize::try_from(u32::from_be_bytes([*n0, *n1, *n2, *n3]))
        else {
            return false;
        };
        let Some(next) =
            length.checked_add(12).and_then(|end| chunks.get(end..))
        else {
            return false;
        };
        match [*a, *b, *c, *d] {
            [b'I', b'D', b'A', b'T'] => image_data |= length > 0,
            [b'I', b'E', b'N', b'D'] => {
                return image_data && length == 0 && next.is_empty();
            },
            [b'I', b'H', b'D', b'R'] |
            [b'a', b'c', b'T', b'L'] |
            [b'f', b'c', b'T', b'L'] |
            [b'f', b'd', b'A', b'T'] => return false,
            tag if tag.iter().all(u8::is_ascii_alphabetic) => {},
            _ => return false,
        }
        chunks = next;
    }
    false
}
