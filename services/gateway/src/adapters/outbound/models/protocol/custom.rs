//! Strict wire contract for operator-hosted Galadril HTTP endpoints.
use anyhow::{Context, Result, bail, ensure};
use galadril_registry::domain::models::{Capability, ModelPlan};
use serde::Deserialize as _;
use serde_json::{Value, json};

use super::{Decoder, Invocation, scores, text, vectors};

const MAX_MEDIA: usize = 34_952_536;
const MAX_VECTOR: usize = 4096;
const MAX_ANSWER: usize = 1_048_576;

pub(super) enum Shape {
    Generation,
    Embedding { query: bool, count: usize },
    Reranking(usize),
    Vision,
    Ocr,
    Transcription,
    Forecast(usize),
    Scientific(usize),
}

fn only(value: &Value, fields: &[&str]) -> bool {
    value.as_object().is_some_and(|object| {
        object.keys().all(|key| fields.contains(&key.as_str()))
    })
}

fn media(data: &str) -> bool {
    (1..=MAX_MEDIA).contains(&data.chars().count())
}

pub(super) fn images_valid(
    images: &[Option<String>],
    permitted: bool,
) -> bool {
    let mut remaining = MAX_MEDIA;
    for image in images.iter().flatten() {
        let size = image.chars().count();
        if !permitted || size == 0 || size > remaining {
            return false;
        }
        remaining -= size;
    }
    true
}

fn vector(value: &Value, size: std::ops::RangeInclusive<usize>) -> bool {
    value.as_array().is_some_and(|items| {
        size.contains(&items.len()) &&
            items.iter().all(|n| n.as_f64().is_some_and(f64::is_finite))
    })
}

fn matrix(
    value: &Value,
    count: std::ops::RangeInclusive<usize>,
) -> Option<usize> {
    let rows = value.as_array()?;
    (count.contains(&rows.len()) &&
        rows.iter().all(|row| vector(row, 1..=MAX_VECTOR)))
    .then_some(rows.len())
}

impl Shape {
    pub(super) fn specialty(
        capability: Capability,
        batch: usize,
        input: &Value,
    ) -> Result<Self> {
        let field = |key: &str| input.get(key).context("Missing model field");
        let string = |key: &str| field(key)?.as_str().context("Expected text");
        match capability {
            Capability::Vision
                if only(input, &["image", "instruction"]) &&
                    media(string("image")?) &&
                    text(string("instruction")?) =>
            {
                Ok(Self::Vision)
            },
            Capability::Ocr
                if only(input, &["image", "language"]) &&
                    media(string("image")?) &&
                    input.get("language").is_none_or(|lang| {
                        lang.is_null() ||
                            lang.as_str()
                                .is_some_and(|s| s.chars().count() <= 32)
                    }) =>
            {
                Ok(Self::Ocr)
            },
            Capability::Transcription
                if only(input, &["audio", "format"]) &&
                    media(string("audio")?) &&
                    matches!(string("format")?, "wav" | "flac" | "mp3") =>
            {
                Ok(Self::Transcription)
            },
            Capability::Forecast
                if only(input, &["observations", "horizon"]) &&
                    vector(field("observations")?, 2..=65_536) =>
            {
                let horizon = field("horizon")?
                    .as_u64()
                    .filter(|n| (1..=4096).contains(n))
                    .context("Invalid forecast horizon")?;
                Ok(Self::Forecast(usize::try_from(horizon)?))
            },
            Capability::Scientific if only(input, &["features"]) => {
                matrix(field("features")?, 1..=batch.min(256))
                    .map(Self::Scientific)
                    .context("Invalid feature batch")
            },
            _ => bail!("Invalid model input"),
        }
    }

    pub(super) fn request(
        self,
        plan: &ModelPlan,
        model: &str,
        input: Value,
    ) -> Invocation {
        let body = Value::Object(
            [
                ("model".to_owned(), Value::String(model.to_owned())),
                ("capability".to_owned(), json!(plan.execution.capability)),
                ("input".to_owned(), input),
            ]
            .into_iter()
            .collect(),
        );
        Invocation {
            path: "execute",
            body,
            decode: Decoder::Custom(self),
        }
    }

    pub(super) fn output(
        self,
        plan: &ModelPlan,
        body: &Value,
    ) -> Result<Value> {
        ensure!(
            only(body, &["output", "usage"]) &&
                body.get("usage").is_none_or(Value::is_object),
            "Unexpected response metadata"
        );
        let output = body.get("output").context("Missing output")?;
        let Some((name, data)) = output
            .as_object()
            .filter(|map| map.len() == 1)
            .and_then(|map| map.iter().next())
        else {
            bail!("Expected one result field")
        };
        let valid = match (self, name.as_str()) {
            (Self::Embedding { query, count }, "vectors") => {
                ensure!(
                    matrix(data, count..=count).is_some(),
                    "Invalid vector batch"
                );
                return vectors(plan, query, count, Vec::deserialize(data)?);
            },
            (Self::Reranking(count), "scores") => {
                ensure!(vector(data, count..=count), "Invalid ranking batch");
                return scores(plan, &Vec::deserialize(data)?);
            },
            (Self::Generation, "text") => data.as_str().is_some_and(|s| {
                (1..=MAX_ANSWER).contains(&s.chars().count())
            }),
            (Self::Vision, "description") => data.as_str().is_some_and(text),
            (Self::Ocr, "lines") => data.as_array().is_some_and(|lines| {
                lines.len() <= 4096 &&
                    lines.iter().all(|line| line.as_str().is_some_and(text))
            }),
            (Self::Transcription, "transcript") => data
                .as_str()
                .is_some_and(|s| s.chars().count() <= MAX_ANSWER),
            (Self::Forecast(horizon), "predictions") => {
                vector(data, horizon..=horizon)
            },
            (Self::Scientific(count), "results") => {
                matrix(data, count..=count).is_some()
            },
            _ => false,
        };
        ensure!(valid, "Invalid model output");
        Ok(output.clone())
    }
}
