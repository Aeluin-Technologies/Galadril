//! Public agent activity and human answers carry no execution authority.

use std::collections::HashSet;

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;

fn identifier(value: &str) -> bool {
    !value.is_empty() &&
        value.len() <= 128 &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'-')
        })
}
fn bounded(value: &str, maximum: usize, empty: bool) -> bool {
    (empty || !value.trim().is_empty()) && value.chars().count() <= maximum
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    Tool,
    Thinking,
    Writing,
    Agent,
    Waiting,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum WarningSource {
    Search,
    Graph,
    Causal,
    Library,
    ReadFile,
    DocumentSearch,
    SearchEvidence,
    Attachment,
    Web,
    RunPython,
    Tool,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PlanOperation {
    Upsert,
    Delete,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum TaskStatus {
    Pending,
    InProgress,
    Completed,
    Cancelled,
    Blocked,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct PlanTask {
    pub id: String,
    pub content: String,
    pub status: TaskStatus,
    #[serde(default)]
    pub active_form: String,
    pub parent_id: Option<String>,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct QuestionOption {
    pub label: String,
    pub description: Option<String>,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Question {
    pub header: String,
    pub question: String,
    pub options: Vec<QuestionOption>,
    #[serde(default)]
    pub multi_select: bool,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ReplySource {
    pub account: String,
    pub message: String,
}

fn mailbox_identifier(value: &str) -> bool {
    value.len() == 32 &&
        value.bytes().all(|byte| {
            byte.is_ascii_digit() || matches!(byte, b'a'..=b'f')
        })
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct WebSite {
    pub origin: String,
    pub result_count: u8,
}

/// Reduces untrusted result URLs to public origins before displaying site
/// identities.
pub fn public_web_origin(value: &str) -> Option<String> {
    let url = reqwest::Url::parse(value).ok()?;
    let host = url.host_str()?;
    if !matches!(url.scheme(), "http" | "https") ||
        !url.username().is_empty() ||
        url.password().is_some() ||
        url.port().is_some() ||
        !host.contains('.') ||
        host.parse::<std::net::IpAddr>().is_ok() ||
        host.ends_with('.') ||
        host.len() > 253 ||
        !host.split('.').all(|label| {
            !label.is_empty() &&
                label.len() <= 63 &&
                label.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() || byte == b'-'
                })
        }) ||
        [
            ".local",
            ".localhost",
            ".internal",
            ".invalid",
            ".test",
            ".lan",
            ".home",
            ".localdomain",
            ".example",
        ]
        .iter()
        .any(|suffix| host.ends_with(suffix))
    {
        return None;
    }
    Some(url.origin().ascii_serialization())
}

pub fn web_research_sites(results: &[Value]) -> Vec<WebSite> {
    let mut sites = std::collections::BTreeMap::<String, u8>::new();
    for item in results.iter().take(8) {
        if let Some(raw) = item.get("url").and_then(Value::as_str) &&
            let Some(origin) = public_web_origin(raw)
        {
            *sites.entry(origin).or_default() += 1;
        }
    }
    sites
        .into_iter()
        .map(|(origin, result_count)| WebSite {
            origin,
            result_count,
        })
        .collect()
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(tag = "type", rename_all = "snake_case", deny_unknown_fields)]
pub enum AgentActivity {
    Usage {
        requests: u64,
        tool_calls: u64,
        input_tokens: u64,
        output_tokens: u64,
        elapsed_seconds: f64,
        cost_usd: Option<f64>,
        stop_reason: Option<String>,
    },
    ToolStatus {
        id: String,
        name: String,
        status: String,
    },
    WebResearch {
        id: String,
        sites: Vec<WebSite>,
    },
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
    Billing {
        provider: String,
        reason: String,
    },
    Python {
        id: String,
        channel: String,
        data: String,
    },
    Warning {
        source: WarningSource,
    },
    Phase {
        phase: Phase,
        agent_id: Option<String>,
    },
    Plan {
        operation: PlanOperation,
        agent_id: Option<String>,
        task: PlanTask,
    },
    Question {
        id: String,
        questions: Vec<Question>,
    },
    QuestionResolved {
        id: String,
        cancelled: bool,
    },
}
#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum UsageActivityKind {
    Usage,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct UsageActivityWire {
    #[serde(rename = "type")]
    _kind: UsageActivityKind,
    requests: u64,
    tool_calls: u64,
    input_tokens: u64,
    output_tokens: u64,
    elapsed_seconds: f64,
    cost_usd: Option<f64>,
    stop_reason: Option<String>,
}

impl UsageActivityWire {
    fn parse(content: &str) -> serde_json::Result<AgentActivity> {
        let wire: Self = serde_json::from_str(content)?;
        Ok(AgentActivity::Usage {
            requests: wire.requests,
            tool_calls: wire.tool_calls,
            input_tokens: wire.input_tokens,
            output_tokens: wire.output_tokens,
            elapsed_seconds: wire.elapsed_seconds,
            cost_usd: wire.cost_usd,
            stop_reason: wire.stop_reason,
        })
    }
}

impl AgentActivity {
    /// Parses activity from the live Scribe boundary. Older stored mail
    /// proposals remain readable through the historical activity schema.
    ///
    /// # Errors
    ///
    /// Rejects invalid payloads and retired mail draft activity.
    pub(crate) fn parse_live(content: &str) -> Result<Self> {
        let activity = Self::parse(content)?;
        ensure!(
            !matches!(activity, Self::EmailDraft { .. }),
            "Mail draft activity is retired"
        );
        Ok(activity)
    }

    /// Screens progress before storage so private reasoning cannot enter
    /// replay.
    ///
    /// # Errors
    ///
    /// Returns an error when the payload exceeds its size limit, fails JSON
    /// decoding, or violates the bounds for its activity kind.
    pub fn parse(content: &str) -> Result<Self> {
        ensure!(content.len() <= 65536, "Activity exceeds limit");
        // With arbitrary_precision, an internally tagged enum can buffer
        // fractional numbers as maps. Decode the usage fields directly from
        // JSON.
        let activity: Self = serde_json::from_str(content)
            .or_else(|_| UsageActivityWire::parse(content))
            .map_err(|_| anyhow::anyhow!("Invalid agent activity"))?;
        match &activity {
            Self::Usage {
                requests,
                tool_calls,
                elapsed_seconds,
                cost_usd,
                stop_reason,
                ..
            } => ensure!(
                *requests <= 1_000_000 &&
                    *tool_calls <= 10_000_000 &&
                    elapsed_seconds.is_finite() &&
                    *elapsed_seconds >= 0.0 &&
                    cost_usd
                        .is_none_or(|cost| cost.is_finite() && cost >= 0.0) &&
                    stop_reason.as_deref().is_none_or(|reason| matches!(
                        reason,
                        "budget" | "timeout" | "error"
                    )),
                "Invalid execution usage"
            ),
            Self::ToolStatus { id, name, status } => ensure!(
                identifier(id) &&
                    identifier(name) &&
                    matches!(
                        status.as_str(),
                        "started" | "completed" | "failed"
                    ),
                "Invalid tool activity"
            ),
            Self::WebResearch { id, sites } => {
                ensure!(
                    identifier(id) && !sites.is_empty() && sites.len() <= 8,
                    "Invalid search activity"
                );
                let mut origins = HashSet::new();
                ensure!(
                    sites.iter().all(|site| site.result_count > 0 &&
                        site.result_count <= 8 &&
                        site.origin.len() <= 300 &&
                        public_web_origin(&site.origin).as_deref() ==
                            Some(site.origin.as_str()) &&
                        origins.insert(&site.origin)),
                    "Invalid public search sites"
                );
            },
            Self::EmailDraft {
                id,
                to,
                cc,
                bcc,
                subject,
                body,
                reply_source,
            } => {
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
                    bounded(subject, 998, false) &&
                        bounded(body, 16384, false) &&
                        !subject.chars().any(char::is_control),
                    "Invalid email content"
                );
                ensure!(
                    to.iter().chain(cc).chain(bcc).all(|address| address
                        .len() <=
                        320 &&
                        address.contains('@') &&
                        !address.chars().any(char::is_control)),
                    "Invalid email recipients"
                );
            },
            Self::Billing { provider, reason } => ensure!(
                matches!(provider.as_str(), "chatgpt" | "api") &&
                    matches!(
                        reason.as_str(),
                        "connected" |
                            "not_connected" |
                            "quota" |
                            "model_unavailable"
                    ),
                "Invalid billing labels"
            ),
            Self::Python { id, channel, data } => {
                ensure!(identifier(id), "Invalid execution ID");
                ensure!(
                    match channel.as_str() {
                        "code" | "output" => data.chars().count() <= 256,
                        "status" => matches!(
                            data.as_str(),
                            "running" | "completed" | "failed"
                        ),
                        "image" =>
                            data.len() <= 2048 &&
                                data.len() -
                                    data.trim_end_matches('=').len() <=
                                    2 &&
                                data.trim_end_matches('=')
                                    .bytes()
                                    .all(|byte| byte
                                        .is_ascii_alphanumeric() ||
                                        matches!(byte, b'+' | b'/')),
                        _ => false,
                    },
                    "Invalid Python activity fragment"
                );
            },
            Self::Warning { .. } => {},
            Self::Phase { agent_id, .. } => ensure!(
                agent_id.as_deref().is_none_or(identifier),
                "Invalid agent ID"
            ),
            Self::Plan { agent_id, task, .. } => {
                ensure!(
                    agent_id.as_deref().is_none_or(identifier) &&
                        identifier(&task.id) &&
                        task.parent_id.as_deref().is_none_or(identifier),
                    "Invalid plan identifier"
                );
                ensure!(
                    bounded(&task.content, 2048, false) &&
                        bounded(&task.active_form, 2048, true),
                    "Invalid plan task"
                );
            },
            Self::Question { id, questions } => {
                ensure!(
                    identifier(id) &&
                        !questions.is_empty() &&
                        questions.len() <= 10,
                    "Invalid question set"
                );
                let mut headers = HashSet::with_capacity(questions.len());
                for question in questions {
                    ensure!(
                        bounded(&question.header, 25, false) &&
                            bounded(&question.question, 500, false) &&
                            headers.insert(question.header.as_str()),
                        "Invalid question"
                    );
                    ensure!(
                        (2..=6).contains(&question.options.len()),
                        "Invalid question options"
                    );
                    let mut labels =
                        HashSet::with_capacity(question.options.len());
                    for option in &question.options {
                        ensure!(
                            bounded(&option.label, 50, false) &&
                                labels.insert(option.label.as_str()) &&
                                option.description.as_deref().is_none_or(
                                    |description| bounded(
                                        description,
                                        200,
                                        true
                                    )
                                ),
                            "Invalid question option"
                        );
                    }
                }
            },
            Self::QuestionResolved { id, .. } => {
                ensure!(identifier(id), "Invalid question ID")
            },
        }
        Ok(activity)
    }
}

#[cfg(test)]
#[test]
fn billing_events_accept_only_public_closed_labels() -> Result<()> {
    AgentActivity::parse(
        r#"{"type":"billing","provider":"api","reason":"quota"}"#,
    )?;
    assert!(AgentActivity::parse(r#"{"type":"billing","provider":"api","reason":"quota","token":"secret"}"#).is_err());
    assert!(
        AgentActivity::parse(
            r#"{"type":"billing","provider":"api","reason":"arbitrary"}"#
        )
        .is_err()
    );
    Ok(())
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct AnswerValue {
    pub header: String,
    #[serde(default)]
    pub selected: Vec<String>,
    pub custom_answer: Option<String>,
}
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct AnswerInput {
    pub id: String,
    pub question_id: String,
    #[serde(default)]
    pub answers: Vec<AnswerValue>,
    #[serde(default)]
    pub cancelled: bool,
    #[serde(default)]
    pub temporary: bool,
}
impl AnswerInput {
    /// Validates answer shape before Scribe checks it against the live
    /// question.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid payload or scope, inconsistent
    /// cancellation, or oversized, duplicate or ambiguous answer values.
    pub fn parse(value: Value) -> Result<Self> {
        ensure!(
            serde_json::to_vec(&value)?.len() <= 65536,
            "Answer exceeds limit"
        );
        let input: Self = serde_json::from_value(value)
            .map_err(|_| anyhow::anyhow!("Invalid human answer"))?;
        ensure!(
            input.id.len() == 32 &&
                input.id.bytes().all(|byte| byte.is_ascii_hexdigit()) &&
                identifier(&input.question_id),
            "Invalid answer scope"
        );
        ensure!(
            input.answers.len() <= 10 &&
                if input.cancelled {
                    input.answers.is_empty()
                } else {
                    !input.answers.is_empty()
                },
            "Invalid answer set"
        );
        let mut headers = HashSet::with_capacity(input.answers.len());
        for answer in &input.answers {
            ensure!(
                bounded(&answer.header, 25, false) &&
                    headers.insert(answer.header.as_str()),
                "Invalid answer header"
            );
            ensure!(
                answer.selected.len() <= 6 &&
                    answer
                        .custom_answer
                        .as_ref()
                        .is_none_or(|_| answer.selected.is_empty()),
                "Ambiguous answer"
            );
            let mut selected = HashSet::with_capacity(answer.selected.len());
            for label in &answer.selected {
                ensure!(
                    bounded(label, 50, false) &&
                        selected.insert(label.as_str()),
                    "Invalid answer selection"
                );
            }
            if let Some(custom) = &answer.custom_answer {
                ensure!(
                    bounded(custom, 4096, false) &&
                        !custom
                            .chars()
                            .any(|character| character.is_control() &&
                                character != '\n'),
                    "Invalid custom answer"
                );
            } else {
                ensure!(!answer.selected.is_empty(), "Missing answer");
            }
        }
        Ok(input)
    }

    pub fn scribe_payload(&self) -> Value {
        serde_json::json!({"question_id":self.question_id,"answers":self.answers.iter().map(|answer| serde_json::json!({"header":answer.header,"selected":answer.selected,"custom_answer":answer.custom_answer})).collect::<Vec<_>>(),"cancelled":self.cancelled})
    }
}

#[cfg(test)]
mod tests {
    use anyhow::{Result, ensure};
    use serde_json::json;

    use super::*;

    #[test]
    fn accepts_fractional_scribe_usage_without_relaxing_the_wire_contract()
    -> Result<()> {
        let wire = r#"{"type":"usage","requests":2,"tool_calls":1,"input_tokens":231,"output_tokens":3,"elapsed_seconds":0.1887491239265278,"cost_usd":0.000024,"stop_reason":null}"#;
        let activity = AgentActivity::parse(wire)?;
        let AgentActivity::Usage {
            elapsed_seconds,
            cost_usd,
            ..
        } = activity
        else {
            anyhow::bail!("Expected a usage activity");
        };
        assert_eq!(elapsed_seconds, 0.1887491239265278);
        assert_eq!(cost_usd, Some(0.000024));

        for invalid in [
            wire.replace("0.1887491239265278", r#""0.1887491239265278""#),
            wire.replace(
                "0.1887491239265278",
                r#"{"$serde_json::private::Number":"0.1887491239265278"}"#,
            ),
            wire.replace("0.000024", r#""0.000024""#),
            wire.replace(
                "0.000024",
                r#"{"$serde_json::private::Number":"0.000024"}"#,
            ),
            wire.replace("0.1887491239265278", "-0.1"),
            wire.replace("0.000024", "-0.1"),
            wire.replace("0.1887491239265278", "1e309"),
            wire.replace(
                r#""stop_reason":null"#,
                r#""stop_reason":"private""#,
            ),
            wire.replace(r#""type":"usage""#, r#""type":"unknown""#),
            wire.replace(r#""requests":2"#, r#""requests":1000001"#),
            wire.replace(
                r#""requests":2"#,
                r#""requests":2,"secret":"denied""#,
            ),
        ] {
            assert!(AgentActivity::parse(&invalid).is_err());
        }
        Ok(())
    }

    #[test]
    fn retired_proposals_are_not_domain_activities() {
        let retired = r#"{"type":"email_draft","id":"draft_1","to":["to@example.org"],"cc":[],"bcc":[],"subject":"Hello","body":"A draft"}"#;
        assert!(serde_json::from_str::<AgentActivity>(retired).is_err());
        assert!(AgentActivity::parse(retired).is_err());
        assert!(AgentActivity::parse_live(retired).is_err());
    }

    #[test]
    fn email_drafts_have_no_sender_or_execution_authority() -> Result<()> {
        let value = serde_json::json!({"type":"email_draft","id":"draft_1","to":["to@example.org"],"cc":[],"bcc":[],"subject":"Hello","body":"A draft"});
        let historical = value.to_string();
        AgentActivity::parse(&historical)?;
        assert!(AgentActivity::parse_live(&historical).is_err());
        let mut injected = value;
        if let Some(fields) = injected.as_object_mut() {
            fields.insert(
                "account".into(),
                serde_json::json!("another-account"),
            );
        }
        ensure!(
            AgentActivity::parse(&injected.to_string()).is_err(),
            "Sender authority must remain in the interface"
        );
        Ok(())
    }

    #[test]
    fn reply_sources_survive_replay_without_accepting_foreign_authority()
    -> Result<()> {
        let value = serde_json::json!({"type":"email_draft","id":"reply","to":["to@example.org"],"cc":[],"bcc":[],"subject":"Re: Question","body":"Reply","reply_source":{"account":"a".repeat(32),"message":"b".repeat(32)}});
        let parsed = AgentActivity::parse(&value.to_string())?;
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
        assert!(AgentActivity::parse(&invalid.to_string()).is_err());
        Ok(())
    }

    #[test]
    fn agent_activity_accepts_bounded_plans_and_questions() -> Result<()> {
        for payload in [
            json!({"type":"phase","phase":"thinking","agent_id":null}),
            json!({"type":"plan","operation":"upsert","agent_id":"news","task":{"id":"research","content":"Check sources","status":"in_progress","active_form":"Checking sources","parent_id":null}}),
            json!({"type":"question","id":"q1","questions":[{"header":"Sources","question":"Which sources?","options":[{"label":"Official","description":null},{"label":"All public","description":null}],"multi_select":false}]}),
            json!({"type":"question_resolved","id":"q1","cancelled":false}),
            json!({"type":"warning","source":"read_file"}),
            json!({"type":"warning","source":"search_evidence"}),
            json!({"type":"warning","source":"document_search"}),
            json!({"type":"python","id":"run1","channel":"code","data":"print(42)"}),
            json!({"type":"python","id":"run1","channel":"status","data":"completed"}),
        ] {
            AgentActivity::parse(&serde_json::to_string(&payload)?)?;
        }
        for invalid in [
            json!({"type":"phase","phase":"thinking","content":"hidden reasoning"}),
            json!({"type":"question","id":"q1","questions":[]}),
            json!({"type":"question","id":"q1","token":"private","questions":[]}),
            json!({"type":"plan","operation":"upsert","task":{"id":"t","content":"x","status":"invalid"}}),
            json!({"type":"question_resolved","id":"invalid/id","cancelled":false}),
            json!({"type":"warning","source":"arbitrary_private_value"}),
            json!({"type":"warning","source":"read_file","details":"private"}),
            json!({"type":"python","id":"run1","channel":"image","data":"<script>"}),
            json!({"type":"python","id":"run1","channel":"code","data":"x".repeat(257)}),
        ] {
            ensure!(
                AgentActivity::parse(&serde_json::to_string(&invalid)?)
                    .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn user_answers_are_bounded_without_credential_fields() -> Result<()> {
        let valid = json!({"id":"a".repeat(32),"questionId":"q1","answers":[{"header":"Sources","selected":["Official"]}],"temporary":false});
        AnswerInput::parse(valid.clone())?;
        for update in [
            json!({"capability":"secret"}),
            json!({"answers":[{"header":"Sources","selected":["Official","Official"]}]}),
            json!({"cancelled":true}),
            json!({"answers":[{"header":"Sources","selected":["Official"],"customAnswer":"Different"}]}),
            json!({"questionId":"x".repeat(129)}),
        ] {
            let mut invalid = valid.clone();
            if let (Some(target), Some(fields)) =
                (invalid.as_object_mut(), update.as_object())
            {
                target.extend(
                    fields
                        .iter()
                        .map(|(key, value)| (key.clone(), value.clone())),
                );
            }
            ensure!(AnswerInput::parse(invalid).is_err());
        }
        Ok(())
    }
}

#[test]
fn public_search_metadata_is_bounded_and_has_no_document_paths() -> Result<()>
{
    let sites = web_research_sites(&[
        serde_json::json!({"url":"https://example.com/a?secret=omitted"}),
        serde_json::json!({"url":"https://example.com/b"}),
        serde_json::json!({"url":"http://127.0.0.1/private"}),
        serde_json::json!({"url":"https://other.example.org/path"}),
    ]);
    ensure!(sites.len() == 2);
    let activity = serde_json::json!({"type":"web_research","id":"search-1","sites":sites});
    AgentActivity::parse(&activity.to_string())?;
    ensure!(!activity.to_string().contains("secret"));
    for origin in [
        "http://localhost",
        "https://127.0.0.1",
        "https://example.com/path",
        "https://example.com?secret=1",
    ] {
        let invalid = serde_json::json!({"type":"web_research","id":"search-1","sites":[{"origin":origin,"result_count":1}]});
        ensure!(AgentActivity::parse(&invalid.to_string()).is_err());
    }
    Ok(())
}
