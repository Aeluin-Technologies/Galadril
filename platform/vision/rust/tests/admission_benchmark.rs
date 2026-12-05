//! Measures the native pre-GOL route check and Pipeline v1 JSON codec.

use std::error::Error;
use std::hint::black_box;
use std::time::{Duration, Instant};

use galadril_vision::admission::{PipelineCommand, admit_command};
use galadril_vision::publication::{
    Publication, PublicationCatalog, ResourceClass,
};
use serde::Serialize;
use serde_json::{Value, json};

const WARMUP: usize = 1_000;
const ITERATIONS: usize = 20_000;

#[derive(Serialize)]
struct Timing {
    samples: usize,
    operations_per_second: f64,
    p50_ns: u64,
    p95_ns: u64,
    p99_ns: u64,
}

fn percentile(
    samples: &[Duration],
    percent: usize,
) -> Result<u64, Box<dyn Error>> {
    let rank = (samples.len() * percent).div_ceil(100);
    let sample = samples
        .get(rank.saturating_sub(1))
        .ok_or("missing sample")?;
    Ok(u64::try_from(sample.as_nanos())?)
}

fn measure<T, E: Error + 'static>(
    mut operation: impl FnMut() -> Result<T, E>,
) -> Result<Timing, Box<dyn Error>> {
    for _ in 0..WARMUP {
        drop(black_box(operation()?));
    }

    let mut samples = Vec::with_capacity(ITERATIONS);
    let started = Instant::now();
    for _ in 0..ITERATIONS {
        let sample_started = Instant::now();
        drop(black_box(operation()?));
        samples.push(sample_started.elapsed());
    }
    let wall_time = started.elapsed();

    samples.sort_unstable();
    Ok(Timing {
        samples: samples.len(),
        operations_per_second: f64::from(u32::try_from(samples.len())?)
            / wall_time.as_secs_f64(),
        p50_ns: percentile(&samples, 50)?,
        p95_ns: percentile(&samples, 95)?,
        p99_ns: percentile(&samples, 99)?,
    })
}

#[test]
#[ignore = "manual CPU benchmark with the exported Python fixture"]
fn measure_vision_admission() -> Result<(), Box<dyn Error>> {
    let fixture = std::env::var_os("VISION_BENCHMARK_COMMAND").ok_or(
        "VISION_BENCHMARK_COMMAND must point to the exported Python fixture",
    )?;
    let wire = std::fs::read(fixture)?;
    let command = PipelineCommand::decode(&wire)?;

    let definition = json!({
        "sources": [{"id": "sales", "topic": "retail.raw", "schema_path": "retail.avsc"}],
        "pipeline": [
            {"step": "infer", "type": "inference", "model": "fixture", "input_from": ["sales"]},
            {"step": "store", "type": "sink", "input_from": ["infer"]}
        ]
    });
    let publication = Publication::from_runtime_definition(
        command.identity().clone(),
        &serde_json::to_vec(&definition)?,
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    let actual = serde_json::to_vec(&command)?;
    assert_eq!(
        serde_json::from_slice::<Value>(&wire)?,
        serde_json::from_slice::<Value>(&actual)?
    );

    let pre_gol_admission = measure(|| {
        admit_command(
            black_box(&catalogue),
            black_box(&command),
            ResourceClass::Cpu,
        )
    })?;
    let encode = measure(|| serde_json::to_vec(black_box(&command)))?;
    let decode = measure(|| PipelineCommand::decode(black_box(&wire)))?;

    println!(
        "{}",
        json!({
            "schema_version": 1,
            "command_bytes": wire.len(),
            "rust_encoded_bytes": actual.len(),
            "pre_gol_admission": pre_gol_admission,
            "encode": encode,
            "decode": decode,
        })
    );
    Ok(())
}
