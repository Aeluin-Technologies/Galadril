use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use ring::aead::LessSafeKey;
use secrecy::{ExposeSecret as _, SecretSlice, SecretString};

use super::envelope;
use crate::application::ports::plugin_vault::{Address, Sealed};
use crate::domain::plugin_vault::Handle;

pub(super) struct Keyring {
    active: String,
    keys: BTreeMap<String, LessSafeKey>,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct KeyConfig {
    active: String,
    keys: BTreeMap<String, SecretString>,
}

impl Keyring {
    pub(super) fn parse(encoded: SecretString) -> Result<Self> {
        let invalid = |_| anyhow::anyhow!("Invalid vault key configuration");
        let config: KeyConfig =
            serde_json::from_str(encoded.expose_secret()).map_err(invalid)?;
        drop(encoded);
        ensure!(
            (1..=16).contains(&config.keys.len()) &&
                config.keys.contains_key(&config.active),
            "Invalid active vault key"
        );
        let mut keys = BTreeMap::new();
        for (id, value) in config.keys {
            ensure!(
                (1..=64).contains(&id.len()) &&
                    id.bytes().all(|b| b.is_ascii_alphanumeric() ||
                        matches!(b, b'_' | b'-')),
                "Invalid vault key identifier"
            );
            let bytes: SecretSlice<u8> =
                base64::engine::general_purpose::STANDARD
                    .decode(value.expose_secret())
                    .map_err(|_| {
                        anyhow::anyhow!("Invalid vault key encoding")
                    })?
                    .into();
            keys.insert(id, envelope::aes_key(bytes.expose_secret())?);
        }
        Ok(Self {
            active: config.active,
            keys,
        })
    }

    fn key(&self, id: &str) -> Result<&LessSafeKey> {
        self.keys.get(id).context("Vault key unavailable")
    }

    pub(super) fn seal(
        &self,
        address: &Address<'_>,
        handle: Handle,
        expires_at: i64,
        value: &SecretString,
    ) -> Result<Sealed> {
        let aad = binding(address, handle, &self.active, expires_at)?;
        let envelope = envelope::seal(
            self.key(&self.active)?,
            &aad,
            value.expose_secret().as_bytes(),
        )?;
        Ok(Sealed {
            key_id: self.active.clone(),
            envelope,
            expires_at,
        })
    }

    pub(super) fn open(
        &self,
        address: &Address<'_>,
        handle: Handle,
        entry: Sealed,
    ) -> Result<SecretString> {
        let aad = binding(address, handle, &entry.key_id, entry.expires_at)?;
        let bytes =
            envelope::open(self.key(&entry.key_id)?, &aad, entry.envelope)?;
        Ok(String::from_utf8(bytes)
            .map_err(|_| anyhow::anyhow!("Invalid vault entry"))?
            .into())
    }
}

fn binding(
    address: &Address<'_>,
    handle: Handle,
    key_id: &str,
    expires_at: i64,
) -> Result<Vec<u8>> {
    Ok(serde_json::to_vec(&(
        address.tenant,
        address.digest,
        handle.reference.as_bytes(),
        handle.revision,
        key_id,
        expires_at,
    ))?)
}

#[cfg(test)]
mod tests {
    use uuid::Uuid;

    use super::*;

    #[test]
    fn rejects_missing_or_malformed_active_key() {
        for config in [
            r#"{"active":"key","keys":{}}"#,
            r#"{"active":"key","keys":{"key":"eA=="}}"#,
            r#"{"active":"key","keys":{"key":"invalid!"}}"#,
        ] {
            assert!(Keyring::parse(config.to_owned().into()).is_err());
        }
    }

    #[test]
    fn envelope_binds_revision_reference_key_and_deadline() -> Result<()> {
        let config = serde_json::json!({"active":"current","keys":{
            "current":base64::engine::general_purpose::STANDARD.encode([7;32]),
            "alias":base64::engine::general_purpose::STANDARD.encode([7;32]),
        }});
        let keys = Keyring::parse(config.to_string().into())?;
        let handle = Handle::parse(&Uuid::new_v4().to_string(), 1)?;
        let address = Address {
            tenant: "tenant_a",
            digest: "scope",
        };
        let seal =
            || keys.seal(&address, handle, 123, &"fixture".to_owned().into());
        let mut alias = seal()?;
        alias.key_id = "alias".to_owned();
        assert!(keys.open(&address, handle, alias).is_err());
        let mut delayed = seal()?;
        delayed.expires_at += 1;
        assert!(keys.open(&address, handle, delayed).is_err());
        assert!(keys.open(&address, handle.next()?, seal()?).is_err());
        let other = Handle {
            reference: Uuid::new_v4(),
            ..handle
        };
        assert!(keys.open(&address, other, seal()?).is_err());
        Ok(())
    }
}
