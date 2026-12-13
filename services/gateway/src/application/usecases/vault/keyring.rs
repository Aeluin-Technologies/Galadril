use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
#[cfg(test)]
use base64::Engine as _;
#[cfg(test)]
use secrecy::ExposeSecret as _;
use secrecy::zeroize::Zeroizing;

use super::envelope;
use super::envelope::{PrivateText, VaultKey};
use crate::application::ports::plugin_vault::{Address, Sealed};
use crate::domain::plugin_vault::Handle;

pub(super) struct Keyring {
    active: String,
    keys: BTreeMap<String, VaultKey>,
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct KeyConfig {
    active: String,
    keys: BTreeMap<String, VaultKey>,
}

impl<'de> serde::Deserialize<'de> for VaultKey {
    fn deserialize<D: serde::Deserializer<'de>>(
        input: D,
    ) -> Result<Self, D::Error> {
        struct Visitor;
        impl serde::de::Visitor<'_> for Visitor {
            type Value = VaultKey;

            fn expecting(
                &self,
                out: &mut std::fmt::Formatter<'_>,
            ) -> std::fmt::Result {
                out.write_str("a Base64 vault key")
            }

            fn visit_str<E: serde::de::Error>(
                self,
                value: &str,
            ) -> Result<VaultKey, E> {
                VaultKey::decode(value)
                    .map_err(|_| E::custom("Invalid vault key"))
            }
        }
        input.deserialize_str(Visitor)
    }
}

impl Keyring {
    pub(super) fn parse(encoded: Zeroizing<String>) -> Result<Self> {
        let invalid = |_| anyhow::anyhow!("Invalid vault key configuration");
        let config: KeyConfig =
            serde_json::from_str(&encoded).map_err(invalid)?;
        drop(encoded);
        ensure!(
            (1..=16).contains(&config.keys.len()) &&
                config.keys.contains_key(&config.active),
            "Invalid active vault key"
        );
        for id in config.keys.keys() {
            ensure!(
                (1..=64).contains(&id.len()) &&
                    id.bytes().all(|b| b.is_ascii_alphanumeric() ||
                        matches!(b, b'_' | b'-')),
                "Invalid vault key identifier"
            );
        }
        Ok(Self {
            active: config.active,
            keys: config.keys,
        })
    }

    fn key(&self, id: &str) -> Result<&VaultKey> {
        self.keys.get(id).context("Vault key unavailable")
    }

    pub(super) fn seal(
        &self,
        address: &Address<'_>,
        handle: Handle,
        expires_at: i64,
        value: &str,
    ) -> Result<Sealed> {
        let aad = binding(address, handle, &self.active, expires_at)?;
        let envelope = envelope::seal(
            &self.key(&self.active)?.expand()?,
            &aad,
            value.as_bytes(),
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
    ) -> Result<PrivateText> {
        let aad = binding(address, handle, &entry.key_id, entry.expires_at)?;
        envelope::open_text(
            &self.key(&entry.key_id)?.expand()?,
            &aad,
            entry.envelope,
        )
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
    fn rotation_keeps_only_configured_keys_readable() -> Result<()> {
        let encode = |byte: u8| {
            base64::engine::general_purpose::STANDARD.encode([byte; 32])
        };
        let config = |active: &str, retain: bool| {
            let mut keys = BTreeMap::from([("new", encode(1))]);
            if retain {
                keys.insert("old", encode(2));
            }
            Keyring::parse(Zeroizing::new(
                serde_json::json!({"active": active, "keys": keys})
                    .to_string(),
            ))
        };
        let handle = Handle::parse(&Uuid::new_v4().to_string(), 1)?;
        let address = Address {
            tenant: "tenant",
            digest: "digest",
        };
        let old = config("old", true)?;
        let encrypt = || old.seal(&address, handle, 123, "fixture");
        let rotated = config("new", true)?;
        let plaintext = rotated.open(&address, handle, encrypt()?)?;
        assert!(plaintext.expose_secret() == "fixture");
        let rewritten =
            rotated.seal(&address, handle, 123, plaintext.expose_secret())?;
        let retired = config("new", false)?;
        assert!(retired.open(&address, handle, encrypt()?).is_err());
        assert!(
            retired.open(&address, handle, rewritten)?.expose_secret() ==
                "fixture"
        );
        Ok(())
    }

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
        let seal = || keys.seal(&address, handle, 123, "fixture");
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
