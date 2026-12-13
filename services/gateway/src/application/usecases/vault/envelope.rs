//! Shared authenticated envelopes for Gateway-owned private data.

use anyhow::{Context, Result};
use ring::aead::{AES_256_GCM, Aad, LessSafeKey, Nonce, UnboundKey};
use ring::rand::{SecureRandom as _, SystemRandom};

const NONCE_BYTES: usize = 12;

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
    let mut envelope =
        Vec::with_capacity(NONCE_BYTES + value.len() + AES_256_GCM.tag_len());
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
    Ok(envelope)
}

/// Verifies before releasing any plaintext.
///
/// # Errors
/// Rejects a malformed envelope, changed scope or invalid tag.
pub(crate) fn open(
    key: &LessSafeKey,
    aad: &[u8],
    mut envelope: Vec<u8>,
) -> Result<Vec<u8>> {
    let (nonce, ciphertext) = envelope
        .split_at_mut_checked(NONCE_BYTES)
        .context("Invalid vault entry")?;
    let nonce = Nonce::try_assume_unique_for_key(nonce)
        .map_err(|_| anyhow::anyhow!("Invalid vault entry"))?;
    let len = key
        .open_in_place(nonce, Aad::from(aad), ciphertext)
        .map_err(|_| anyhow::anyhow!("Invalid vault entry"))?
        .len();
    envelope.copy_within(NONCE_BYTES..NONCE_BYTES + len, 0);
    envelope.truncate(len);
    Ok(envelope)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encrypted_value_requires_its_exact_context_and_key() -> Result<()> {
        let key = aes_key(&[7; 32])?;
        let data = b"bounded fixture";
        let bytes = seal(&key, b"scope", data)?;
        assert_ne!(bytes, seal(&key, b"scope", data)?);
        assert_eq!(open(&key, b"scope", bytes.clone())?, data);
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
