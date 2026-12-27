//! Shared authenticated envelopes for Gateway-owned private data.

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use ring::aead::{AES_256_GCM, Aad, LessSafeKey, Nonce, UnboundKey};
use ring::rand::{SecureRandom as _, SystemRandom};
use secrecy::zeroize::{Zeroize as _, Zeroizing};
use secrecy::{ExposeSecret, ExposeSecretMut as _, SecretBox};

const NONCE_BYTES: usize = 12;

/// Authenticated UTF-8. Never implicitly clone, serialize or format it.
pub(crate) struct PrivateText(Zeroizing<String>);

impl PrivateText {
    /// Transfer the allocation only to the authorized legacy GraphQL scalar.
    /// The transport owns its destruction after this boundary.
    pub(crate) fn into_graphql_string(mut self) -> String {
        std::mem::take(&mut *self.0)
    }
}

impl ExposeSecret<str> for PrivateText {
    fn expose_secret(&self) -> &str {
        &self.0
    }
}

/// Keep only the original bytes between operations. The ring key schedule
/// has no public wipe contract and must never become part of a stored keyring.
pub(crate) struct VaultKey(SecretBox<[u8; 32]>);

impl VaultKey {
    /// Create a process-local key for short-lived authenticated envelopes.
    ///
    /// # Errors
    /// Rejects an unavailable operating-system random source.
    pub(crate) fn generate() -> Result<Self> {
        let mut bytes = SecretBox::new(Box::new([0_u8; 32]));
        SystemRandom::new()
            .fill(bytes.expose_secret_mut())
            .map_err(|_| anyhow::anyhow!("Random source unavailable"))?;
        Ok(Self(bytes))
    }

    /// Decode directly into the protected, final allocation.
    ///
    /// # Errors
    /// Rejects malformed Base64 and keys of any other length.
    pub(crate) fn decode(value: &str) -> Result<Self> {
        let mut bytes = SecretBox::new(Box::new([0_u8; 32]));
        let count = base64::engine::general_purpose::STANDARD
            .decode_slice(value, bytes.expose_secret_mut())
            .map_err(|_| anyhow::anyhow!("Invalid vault key encoding"))?;
        ensure!(count == 32, "Invalid vault key");
        Ok(Self(bytes))
    }

    /// # Errors
    /// Reports key initialization failure without disclosing key material.
    pub(crate) fn expand(&self) -> Result<LessSafeKey> {
        aes_key(self.0.expose_secret())
    }
}

/// Decode variable-length private inputs without a temporary unguarded Vec.
///
/// # Errors
/// Returns an opaque error even after a partially successful decode.
pub(crate) fn decode_private(
    engine: &base64::engine::GeneralPurpose,
    encoded: &str,
) -> Result<Zeroizing<Vec<u8>>> {
    let mut buffer =
        Zeroizing::new(vec![0; base64::decoded_len_estimate(encoded.len())]);
    let count = engine
        .decode_slice(encoded, &mut buffer)
        .map_err(|_| anyhow::anyhow!("Invalid private data encoding"))?;
    buffer.truncate(count);
    Ok(buffer)
}

/// Decodes exactly one 256-bit AES key.
///
/// # Errors
/// Rejects all other sizes.
pub(crate) fn aes_key(bytes: &[u8]) -> Result<LessSafeKey> {
    UnboundKey::new(&AES_256_GCM, bytes)
        .map(LessSafeKey::new)
        .map_err(|_| anyhow::anyhow!("Invalid vault key"))
}

/// Preserves Pengolo's nonce || ciphertext || tag representation.
///
/// # Errors
/// Rejects random source or authentication failures.
pub(crate) fn seal(
    key: &LessSafeKey,
    aad: &[u8],
    value: &[u8],
) -> Result<Vec<u8>> {
    let mut nonce = [0; NONCE_BYTES];
    SystemRandom::new()
        .fill(&mut nonce)
        .map_err(|_| anyhow::anyhow!("Vault unavailable"))?;
    let capacity = value
        .len()
        .checked_add(NONCE_BYTES + AES_256_GCM.tag_len())
        .context("Envelope too large")?;
    let mut envelope = Zeroizing::new(Vec::with_capacity(capacity));
    envelope.extend_from_slice(&nonce);
    envelope.extend_from_slice(value);
    let bytes = envelope
        .get_mut(NONCE_BYTES..)
        .context("Missing envelope")?;
    let tag = key
        .seal_in_place_separate_tag(
            Nonce::assume_unique_for_key(nonce),
            Aad::from(aad),
            bytes,
        )
        .map_err(|_| anyhow::anyhow!("Vault unavailable"))?;
    envelope.extend_from_slice(tag.as_ref());
    Ok(std::mem::take(&mut *envelope))
}

/// Verifies before releasing any plaintext.
///
/// # Errors
/// Rejects a malformed envelope, changed scope or invalid tag.
pub(crate) fn open(
    key: &LessSafeKey,
    aad: &[u8],
    envelope: Vec<u8>,
) -> Result<Zeroizing<Vec<u8>>> {
    let mut buffer = Zeroizing::new(envelope);
    let nonce = buffer.get(..NONCE_BYTES).context("Invalid vault entry")?;
    let nonce = Nonce::try_assume_unique_for_key(nonce)
        .map_err(|_| anyhow::anyhow!("Invalid vault entry"))?;
    let len = key
        .open_within(nonce, Aad::from(aad), &mut buffer, NONCE_BYTES..)
        .map_err(|_| anyhow::anyhow!("Invalid vault entry"))?
        .len();
    // The overlap permitted by open_within leaves the trailing bytes
    // unspecified.
    buffer
        .get_mut(len..)
        .context("Invalid vault entry")?
        .zeroize();
    buffer.truncate(len);
    Ok(buffer)
}

/// Validate in place and preserve the original allocation and spare capacity.
///
/// # Errors
/// Rejects invalid authentication or UTF-8 without retaining the rejected
/// bytes.
pub(crate) fn open_text(
    key: &LessSafeKey,
    aad: &[u8],
    envelope: Vec<u8>,
) -> Result<PrivateText> {
    let mut bytes = open(key, aad, envelope)?;
    match String::from_utf8(std::mem::take(&mut *bytes)) {
        Ok(text) => Ok(PrivateText(Zeroizing::new(text))),
        Err(error) => {
            error.into_bytes().zeroize();
            anyhow::bail!("Invalid vault entry")
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn legacy_nonce_ciphertext_tag_layout_accepts_a_known_empty_message()
    -> Result<()> {
        let key = VaultKey::decode(
            &base64::engine::general_purpose::STANDARD.encode([0; 32]),
        )?;
        let mut wire = vec![0; 12];
        wire.extend_from_slice(&[
            0x53, 0x0f, 0x8a, 0xfb, 0xc7, 0x45, 0x36, 0xb9, 0xa9, 0x63, 0xb4,
            0xf1, 0xc4, 0xcb, 0x73, 0x8b,
        ]);
        assert!(open(&key.expand()?, b"", wire)?.is_empty());
        Ok(())
    }

    #[test]
    fn only_exact_keys_decode_and_failures_are_opaque() -> Result<()> {
        for size in 0..=65 {
            let encoded = base64::engine::general_purpose::STANDARD
                .encode(vec![7; size]);
            assert_eq!(VaultKey::decode(&encoded).is_ok(), size == 32);
        }
        let malformed = format!("{}!!!!", "AQID".repeat(10));
        let error = VaultKey::decode(&malformed)
            .err()
            .context("Malformed key accepted")?;
        assert!(!format!("{error:?}").contains("AQID"));
        Ok(())
    }

    #[test]
    fn protected_open_reuses_the_encrypted_allocation() -> Result<()> {
        let key = aes_key(&[3; 32])?;
        for size in [0, 1, 11, 12, 15, 16, 17, 31, 32, 255, 4096, 16384] {
            let input = vec![b'x'; size];
            let encoded = seal(&key, b"scope", &input)?;
            assert_eq!(
                encoded.len(),
                NONCE_BYTES + size + AES_256_GCM.tag_len()
            );
            let allocation = encoded.as_ptr();
            let plaintext = open(&key, b"scope", encoded)?;
            assert_eq!(allocation, plaintext.as_ptr());
            assert!(plaintext.as_slice() == input);
        }
        Ok(())
    }

    #[test]
    fn invalid_plaintext_never_reaches_diagnostics() -> Result<()> {
        let key = aes_key(&[5; 32])?;
        let encoded = seal(&key, b"scope", b"private-marker\xff")?;
        let error = open_text(&key, b"scope", encoded)
            .err()
            .context("Expected invalid UTF-8")?;
        assert!(!format!("{error:?}").contains("private-marker"));
        Ok(())
    }

    #[test]
    fn encrypted_value_requires_its_exact_context_and_key() -> Result<()> {
        let key = aes_key(&[7; 32])?;
        let data = b"bounded fixture";
        let bytes = seal(&key, b"scope", data)?;
        assert_ne!(bytes, seal(&key, b"scope", data)?);
        assert!(open(&key, b"scope", bytes.clone())?.as_slice() == data);
        assert!(open(&key, b"other", bytes.clone()).is_err());
        assert!(open(&aes_key(&[8; 32])?, b"scope", bytes.clone()).is_err());
        for len in 0..bytes.len() {
            assert!(
                open(
                    &key,
                    b"scope",
                    bytes.iter().take(len).copied().collect()
                )
                .is_err()
            );
            let mut corrupted = bytes.clone();
            *corrupted.get_mut(len).context("fixture index")? ^= 1;
            assert!(open(&key, b"scope", corrupted).is_err());
        }
        Ok(())
    }
}
