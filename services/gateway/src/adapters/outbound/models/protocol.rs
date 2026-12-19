//! Transport compatibility never infers an unadvertised capability.
mod custom;

use anyhow::{Context, Result, bail, ensure};
use galadril_registry::domain::models::{Capability, ModelPlan};
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct Embedding {
    texts: Vec<String>,
    #[serde(default)]
    query: bool,
    #[serde(default)]
    images: Vec<Option<String>>,
    execution_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    purpose: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ranking {
    query: String,
    documents: Vec<String>,
}

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct Message {
    role: String,
    content: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Generation {
    messages: Vec<Message>,
    max_tokens: Option<u32>,
    temperature: Option<f64>,
}

enum Decoder {
    Vectors {
        query: bool,
        count: usize,
        cohere: bool,
    },
    Scores(usize),
    Text,
    Custom(custom::Shape),
}

pub(super) struct Invocation {
    pub path: &'static str,
    pub body: Value,
    decode: Decoder,
}

fn text(input: &str) -> bool {
    (1..=16_384).contains(&input.chars().count())
}

impl Invocation {
    pub(super) fn new(
        plan: &ModelPlan,
        protocol: &str,
        input: Value,
    ) -> Result<Self> {
        let model = &plan.execution.model;
        let batch = usize::from(plan.definition.max_batch);
        ensure!(batch > 0 && input.is_object(), "Invalid model request");
        let (path, body, decode) = match (plan.execution.capability, protocol)
        {
            (
                Capability::Generation,
                "openai_chat" | "mistral_chat" | "galadril_http",
            ) => {
                ensure!(
                    input
                        .get("messages")
                        .and_then(Value::as_array)
                        .is_some_and(|messages| messages
                            .iter()
                            .all(Value::is_object)) &&
                        input.get("max_tokens").is_none_or(Value::is_u64) &&
                        input
                            .get("temperature")
                            .is_none_or(Value::is_number),
                    "Invalid generation settings"
                );
                let request: Generation = serde_json::from_value(input)?;
                let tokens = request.max_tokens.unwrap_or(1024);
                let temperature = request.temperature.unwrap_or(0.);
                ensure!(
                    (1..=128).contains(&request.messages.len()) &&
                        request.messages.iter().all(|message| matches!(
                            message.role.as_str(),
                            "user" | "system" | "assistant"
                        ) && text(
                            &message.content
                        )) &&
                        (1..=plan.definition.context.min(131_072))
                            .contains(&tokens) &&
                        (0.0..=2.0).contains(&temperature),
                    "Invalid generation input"
                );
                if protocol == "galadril_http" {
                    return Ok(custom::Shape::Generation.request(plan,model,
                        json!({"messages":request.messages,"temperature":temperature,"max_tokens":tokens})));
                }
                (
                    "chat/completions",
                    json!({"model":model,"messages":request.messages,"temperature":temperature,"max_tokens":tokens}),
                    Decoder::Text,
                )
            },
            (
                Capability::Embedding,
                "openai_embeddings" | "mistral_embeddings" | "cohere_embed" |
                "galadril_http",
            ) => {
                ensure!(
                    input.get("purpose").is_none_or(Value::is_string),
                    "Invalid embedding purpose"
                );
                return Self::embed(
                    plan,
                    protocol,
                    serde_json::from_value(input)?,
                );
            },
            (
                Capability::Reranking,
                "cohere_rerank" | "vllm_rerank" | "galadril_http",
            ) => {
                let request: Ranking = serde_json::from_value(input)?;
                let count = request.documents.len();
                ensure!(
                    text(&request.query) &&
                        (1..=batch.min(256)).contains(&count) &&
                        request
                            .documents
                            .iter()
                            .all(|document| text(document)),
                    "Invalid ranking input"
                );
                if protocol == "galadril_http" {
                    return Ok(custom::Shape::Reranking(count).request(plan,model,
                        json!({"query":request.query,"documents":request.documents})));
                }
                (
                    "rerank",
                    json!({"model":model,"query":request.query,"documents":request.documents,"top_n":count}),
                    Decoder::Scores(count),
                )
            },
            (_, "galadril_http") => {
                let shape = custom::Shape::specialty(
                    plan.execution.capability,
                    batch,
                    &input,
                )?;
                return Ok(shape.request(plan, model, input));
            },
            _ => bail!("Unsupported model protocol"),
        };
        Ok(Self { path, body, decode })
    }

    fn embed(
        plan: &ModelPlan,
        protocol: &str,
        mut request: Embedding,
    ) -> Result<Self> {
        let profile =
            plan.embedding_profile.as_ref().context("Missing space")?;
        let (encoder, definition) = if request.query {
            (
                profile.query(),
                &plan
                    .query
                    .as_ref()
                    .context("Missing query encoder")?
                    .definition,
            )
        } else {
            (profile.index(), &plan.definition)
        };
        let count = request.texts.len();
        ensure!(
            (1..=usize::from(definition.max_batch).min(32)).contains(&count) &&
                request.texts.iter().all(|item| text(item)) &&
                encoder.modalities().iter().any(|m| m == "text") &&
                custom::images_valid(
                    &request.images,
                    protocol == "galadril_http" &&
                        encoder.modalities().iter().any(|m| m == "image")
                ) &&
                (request.images.is_empty() ||
                    (!request.query && request.images.len() == count)) &&
                request
                    .execution_id
                    .as_deref()
                    .is_none_or(|id| id == encoder.execution_id()) &&
                match request.purpose.as_deref() {
                    None | Some("document") => true,
                    Some("entity") =>
                        count == 1 &&
                            request.images.is_empty() &&
                            request.execution_id.is_some() &&
                            profile.dimension() == 1024,
                    _ => false,
                },
            "Invalid embedding input"
        );
        let contract = serde_json::to_value(encoder)?;
        let instruction = contract
            .get("instruction")
            .and_then(Value::as_str)
            .context("Missing encoder instruction")?;
        for item in &mut request.texts {
            item.insert_str(0, instruction);
        }
        if protocol == "galadril_http" {
            ensure!(
                request.texts.iter().all(|item| text(item)),
                "Embedding instruction too long"
            );
            return Ok(custom::Shape::Embedding {
                query: request.query,
                count,
            }
            .request(
                plan,
                encoder.model(),
                serde_json::to_value(request)?,
            ));
        }
        let cohere = protocol == "cohere_embed";
        let (path, body) = match protocol {
            "cohere_embed" => (
                "embed",
                json!({"model":encoder.model(),"texts":request.texts,"input_type":if request.query{"search_query"}else{"search_document"},"embedding_types":["float"]}),
            ),
            "openai_embeddings" | "mistral_embeddings" => {
                let mut payload =
                    json!({"model":encoder.model(),"input":request.texts});
                if contract.pointer("/parameters/dimensions").is_some() {
                    let field = if protocol == "openai_embeddings" {
                        "dimensions"
                    } else {
                        "output_dimension"
                    };
                    payload
                        .as_object_mut()
                        .context("Missing embedding body")?
                        .insert(field.into(), json!(profile.dimension()));
                }
                ("embeddings", payload)
            },
            _ => bail!("Unsupported embedding protocol"),
        };
        Ok(Self {
            path,
            body,
            decode: Decoder::Vectors {
                query: request.query,
                count,
                cohere,
            },
        })
    }

    pub(super) fn output(
        self,
        plan: &ModelPlan,
        body: &Value,
    ) -> Result<Value> {
        match self.decode {
            Decoder::Text => {
                let content = body
                    .pointer("/choices/0/message/content")
                    .context("Missing completion")?;
                let answer = match content {
                    Value::String(value) => value.clone(),
                    Value::Array(parts) if parts.len() <= 1024 => {
                        let mut text = String::new();
                        for chunk in parts {
                            ensure!(
                                chunk.get("type").and_then(Value::as_str) ==
                                    Some("text"),
                                "Non-text completion"
                            );
                            text.push_str(
                                chunk
                                    .get("text")
                                    .and_then(Value::as_str)
                                    .context("Missing text")?,
                            );
                        }
                        text
                    },
                    _ => bail!("Invalid completion"),
                };
                ensure!(
                    (1..=1_048_576).contains(&answer.len()),
                    "Invalid completion size"
                );
                Ok(json!({"text":answer}))
            },
            Decoder::Scores(count) => {
                let values: Vec<f64> =
                    ordered(body, "results", "relevance_score", count)?;
                scores(plan, &values)
            },
            Decoder::Vectors {
                query,
                count,
                cohere,
            } => {
                let values: Vec<Vec<f64>> = if cohere {
                    serde_json::from_value(
                        body.pointer("/embeddings/float")
                            .context("Missing embeddings")?
                            .clone(),
                    )?
                } else {
                    ordered(body, "data", "embedding", count)?
                };
                vectors(plan, query, count, values)
            },
            Decoder::Custom(shape) => shape.output(plan, body),
        }
    }
}

fn scores(plan: &ModelPlan, scores: &[f64]) -> Result<Value> {
    ensure!(
        scores.iter().all(|score| (0.0..=1.0).contains(score)),
        "Invalid ranking scores"
    );
    Ok(json!({"profile_id":plan.execution.contract_sha256,"scores":scores}))
}

fn vectors(
    plan: &ModelPlan,
    query: bool,
    count: usize,
    mut vectors: Vec<Vec<f64>>,
) -> Result<Value> {
    let profile = plan.embedding_profile.as_ref().context("Missing space")?;
    let encoder = if query {
        profile.query()
    } else {
        profile.index()
    };
    ensure!(vectors.len() == count, "Incomplete embeddings");
    for vector in &mut vectors {
        let norm =
            vector.iter().map(|value| value * value).sum::<f64>().sqrt();
        ensure!(
            vector.len() == profile.dimension() &&
                norm.is_finite() &&
                norm > 0.0,
            "Invalid embedding"
        );
        for value in vector {
            *value /= norm;
        }
    }
    Ok(
        json!({"profile_id":encoder.execution_id(),"encoder":encoder,"vectors":vectors}),
    )
}

fn ordered<T: serde::de::DeserializeOwned>(
    body: &Value,
    rows: &str,
    field: &str,
    count: usize,
) -> Result<Vec<T>> {
    let entries = body
        .get(rows)
        .and_then(Value::as_array)
        .filter(|entries| entries.len() == count)
        .context("Wrong response count")?;
    let mut output: Vec<_> = (0..count).map(|_| None).collect();
    for entry in entries {
        let index = entry
            .get("index")
            .and_then(Value::as_u64)
            .context("Missing index")?;
        let slot = output
            .get_mut(usize::try_from(index)?)
            .context("Unexpected index")?;
        let item = serde_json::from_value::<T>(
            entry.get(field).context("Missing value")?.clone(),
        )?;
        ensure!(slot.replace(item).is_none(), "Duplicate response index");
    }
    output
        .into_iter()
        .collect::<Option<_>>()
        .context("Missing response")
}

#[cfg(test)]
#[path = "../../../../tests/support/model_protocol.rs"]
mod tests;
