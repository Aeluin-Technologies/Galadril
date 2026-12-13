//! Signalprobe implements the Local frame contract without access to the host.

use std::io::Cursor;

use serde_json::{Value, json};

use super::{Configuration, serve};

const WORKER: &str = "00000000-0000-4000-8000-000000000001";
const PUBLICATION: &str =
    "1111111111111111111111111111111111111111111111111111111111111111";
const ARTIFACT: &str =
    "2222222222222222222222222222222222222222222222222222222222222222";

fn configuration() -> Result<Configuration, std::io::Error> {
    Configuration::parse(
        [
            "--profile",
            "signalprobe",
            "--entrypoint",
            "count_words",
            "--capability-id",
            "signalprobe.algorithm.count",
            "--capability-version",
            "7.2.1",
            "--publication-sha256",
            PUBLICATION,
            "--artifact-sha256",
            ARTIFACT,
        ]
        .map(str::to_owned),
    )
}

fn execute(
    id: u64,
    artifact: &str,
    version: &str,
    parameters: &Value,
) -> Value {
    json!({"version":1,"id":id,"operation":{
        "type":"execute","worker":WORKER,"entrypoint":"count_words",
        "input":{
            "plugin_binding":{
                "capability_id":"signalprobe.algorithm.count",
                "capability_version":version,
                "publication_sha256":PUBLICATION,"artifact_sha256":artifact,
            },"data":"Four words happen here.","parameters":parameters,
        }
    }})
}

#[test]
fn exact_binding_returns_count_and_retires()
-> Result<(), Box<dyn std::error::Error>> {
    let requests = [
        json!({"version":1,"id":1,"operation":{
            "type":"start","worker":WORKER,"profile":"signalprobe",
            "resources":{"cpu_millis":1000,"memory_bytes":1048576,"gpu_millis":0,"vram_bytes":0}
        }}),
        execute(2, ARTIFACT, "7.2.1", &json!({})),
        json!({"version":1,"id":3,"operation":{"type":"load","worker":WORKER,"model":"no-model"}}),
        execute(4, PUBLICATION, "7.2.1", &json!({})),
        execute(5, ARTIFACT, "7.2.0", &json!({})),
        execute(6, ARTIFACT, "7.2.1", &json!({"privilege":"write"})),
        execute(7, ARTIFACT, "7.2.1", &json!({})),
        json!({"version":1,"id":8,"operation":{"type":"destroy","worker":WORKER}}),
        json!({"version":1,"id":9,"operation":{"type":"status","worker":WORKER}}),
        execute(10, ARTIFACT, "7.2.1", &json!({})),
    ];
    let mut input = Vec::new();
    for request in &requests {
        serde_json::to_writer(&mut input, request)?;
        input.push(b'\n');
    }
    let mut output = Vec::new();
    serve(Cursor::new(input), &mut output, &configuration()?)?;
    let replies: Vec<Value> = serde_json::Deserializer::from_slice(&output)
        .into_iter()
        .collect::<Result<_, _>>()?;

    let ack = json!({"type":"ack"});
    let invalid_state = json!({"type":"error","code":"invalid_state"});
    let invalid_request = json!({"type":"error","code":"invalid_request"});
    let result = json!({"type":"result","output":{"type":"completed","output":{"proposal":{"words":4}}}});
    let expected = [
        ack.clone(),
        invalid_state.clone(),
        ack.clone(),
        invalid_request.clone(),
        invalid_request.clone(),
        invalid_request,
        result,
        ack,
        json!({"type":"status","state":"absent"}),
        invalid_state,
    ];
    assert_eq!(replies.len(), expected.len());
    for (index, (reply, outcome)) in replies.iter().zip(expected).enumerate() {
        assert_eq!(
            *reply,
            json!({"version":1,"id":index + 1,"outcome":outcome})
        );
    }
    Ok(())
}

#[test]
fn rejects_unterminated_frames_without_a_response()
-> Result<(), Box<dyn std::error::Error>> {
    let mut output = Vec::new();
    assert!(
        serve(Cursor::new(b"{}"), &mut output, &configuration()?).is_err()
    );
    assert!(output.is_empty());
    Ok(())
}
