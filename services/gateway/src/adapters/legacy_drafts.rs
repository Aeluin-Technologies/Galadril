//! Read-only compatibility with proposals stored before mail was retired.
//!
//! Only the persistence and history adapters use this wire format. A reply
//! reference identifies historic content and grants no access or execution.

use anyhow::{Result, ensure};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::{Map, Value};

/// Keep existing generation history when an older generation completes.
/// Current generations never acquire the retired field.
pub(super) fn carry_forward(
    generation: &Map<String, Value>,
    message: &mut Map<String, Value>,
) {
    if let Some(history) = generation.get("emailDrafts") {
        message.insert("emailDrafts".into(), history.clone());
    }
}

/// Preserve valid proposal bytes and legacy opaque identifiers. Skip
/// malformed proposals individually so they cannot suppress valid siblings.
///
/// # Errors
///
/// Rejects history that is not an array of strings.
pub(super) fn replay<'de, D: Deserializer<'de>>(
    input: D,
) -> Result<Vec<String>, D::Error> {
    let mut history = Vec::<String>::deserialize(input)?;
    history.retain(|entry| {
        identifier(entry) || HistoricalDraft::parse(entry).is_ok()
    });
    Ok(history)
}

fn identifier(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 128 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'-')
        })
}

fn bounded(value: &str, maximum: usize) -> bool {
    !value.trim().is_empty() && value.chars().count() <= maximum
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct ReplySource {
    account: String,
    message: String,
}

fn mailbox_identifier(value: &str) -> bool {
    value.len() == 32 &&
        value.bytes().all(|byte| {
            byte.is_ascii_digit() || matches!(byte, b'a'..=b'f')
        })
}

#[derive(Deserialize, Serialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
enum HistoricalDraft {
    EmailDraft {
        id: String,
        to: Vec<String>,
        cc: Vec<String>,
        bcc: Vec<String>,
        subject: String,
        body: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reply_source: Option<ReplySource>,
    },
}

impl HistoricalDraft {
    fn parse(content: &str) -> Result<Self> {
        ensure!(content.len() <= 65536, "Proposal exceeds limit");
        let draft: Self = serde_json::from_str(content)
            .map_err(|_| anyhow::anyhow!("Invalid historical proposal"))?;
        let Self::EmailDraft {
            id,
            to,
            cc,
            bcc,
            subject,
            body,
            reply_source,
        } = &draft;

        ensure!(
            reply_source.as_ref().is_none_or(|source| {
                mailbox_identifier(&source.account) &&
                    mailbox_identifier(&source.message)
            }),
            "Invalid reply source"
        );
        ensure!(
            identifier(id) &&
                !to.is_empty() &&
                to.len() <= 20 &&
                cc.len() <= 20 &&
                bcc.len() <= 20,
            "Invalid email proposal"
        );
        ensure!(
            bounded(subject, 998) &&
                bounded(body, 16384) &&
                !subject.chars().any(char::is_control),
            "Invalid email content"
        );
        ensure!(
            to.iter().chain(cc).chain(bcc).all(
                |address| address.len() <= 320 &&
                    address.contains('@') &&
                    !address.chars().any(char::is_control)
            ),
            "Invalid email recipients"
        );

        Ok(draft)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::domain::agent_activity::AgentActivity;

    #[test]
    fn only_existing_generation_history_is_carried_forward() {
        let mut generation = Map::new();
        let mut message = Map::new();
        carry_forward(&generation, &mut message);
        assert!(message.is_empty());
        generation
            .insert("emailDrafts".into(), serde_json::json!(["proposal"]));
        generation.insert("private".into(), Value::Null);
        carry_forward(&generation, &mut message);
        assert_eq!(
            Value::Object(message),
            serde_json::json!({"emailDrafts":["proposal"]})
        );
    }

    #[test]
    fn replay_enforces_the_retired_wire_limits() -> Result<()> {
        let baseline = serde_json::json!({"type":"email_draft","id":"draft_1","to":["to@example.org"],"cc":[],"bcc":[],"subject":"Hello","body":"A draft"});
        for (field, invalid) in [
            ("type", serde_json::json!("billing")),
            ("id", serde_json::json!("a/b")),
            ("to", serde_json::json!([])),
            ("cc", serde_json::json!(vec!["a@b"; 21])),
            ("bcc", serde_json::json!(["no-address"])),
            ("subject", serde_json::json!("header\ninjection")),
            ("body", serde_json::json!("x".repeat(16385))),
            (
                "reply_source",
                serde_json::json!({"account":"a".repeat(32),"message":"X".repeat(32)}),
            ),
        ] {
            let mut draft = baseline.clone();
            draft
                .as_object_mut()
                .ok_or_else(|| anyhow::anyhow!("Expected draft"))?
                .insert(field.into(), invalid);
            assert!(HistoricalDraft::parse(&draft.to_string()).is_err());
        }
        let oversized = format!("{}{}", " ".repeat(65536), baseline);
        assert!(HistoricalDraft::parse(&oversized).is_err());
        Ok(())
    }

    #[test]
    fn email_drafts_have_no_sender_or_execution_authority() -> Result<()> {
        let value = serde_json::json!({"type":"email_draft","id":"draft_1","to":["to@example.org"],"cc":[],"bcc":[],"subject":"Hello","body":"A draft"});
        let historical = value.to_string();
        HistoricalDraft::parse(&historical)?;
        assert!(AgentActivity::parse_live(&historical).is_err());
        let mut injected = value;
        if let Some(fields) = injected.as_object_mut() {
            fields.insert(
                "account".into(),
                serde_json::json!("another-account"),
            );
        }
        ensure!(
            HistoricalDraft::parse(&injected.to_string()).is_err(),
            "Sender authority must remain in the interface"
        );
        Ok(())
    }

    #[test]
    fn reply_sources_survive_replay_without_accepting_foreign_authority()
    -> Result<()> {
        let value = serde_json::json!({"type":"email_draft","id":"reply","to":["to@example.org"],"cc":[],"bcc":[],"subject":"Re: Question","body":"Reply","reply_source":{"account":"a".repeat(32),"message":"b".repeat(32)}});
        let parsed = HistoricalDraft::parse(&value.to_string())?;
        assert_eq!(serde_json::to_value(parsed)?, value);
        let mut invalid = value;
        if let Some(source) = invalid
            .get_mut("reply_source")
            .and_then(Value::as_object_mut)
        {
            source.insert("tenant".into(), serde_json::json!("foreign"));
        } else {
            anyhow::bail!("Reply source missing");
        }
        assert!(HistoricalDraft::parse(&invalid.to_string()).is_err());
        Ok(())
    }
}
