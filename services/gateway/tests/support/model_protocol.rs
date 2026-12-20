//! A ranking is a permutation of the exact admitted input ordinals.
use super::*;

#[test]
fn rank_response_is_reordered_and_rejects_missing_or_duplicate_ordinals()
-> Result<()> {
    let read =
        |body: Value| ordered::<f64>(&body, "results", "relevance_score", 2);
    let a = json!({"index":0,"relevance_score":0.1});
    let b = json!({"index":1,"relevance_score":0.9});
    assert_eq!(read(json!({"results":[b,a]}))?, [0.1, 0.9]);
    assert!(read(json!({"results":[b,b]})).is_err());
    assert!(read(json!({"results":[a]})).is_err());
    assert!(
        read(json!({"results":[a,{"index":2,"relevance_score":0.8}]}))
            .is_err()
    );
    Ok(())
}

#[test]
fn execution_parameters_omit_content_and_reject_objects_as_settings()
-> Result<()> {
    use crate::domain::models::ExecutionParameters;
    let input = json!({"temperature":0.5,"max_tokens":20,"messages":[{"content":"private"}]});
    let result =
        ExecutionParameters::from_input(Capability::Generation, &input)?;
    assert_eq!(
        serde_json::to_value(result)?,
        json!({"temperature":0.5,"max_tokens":20})
    );
    let invalid = json!({"temperature":{"content":"private"}});
    assert!(
        ExecutionParameters::from_input(Capability::Generation, &invalid)
            .is_err()
    );
    let malicious = json!({"query":true,"purpose":"secret"});
    assert!(
        ExecutionParameters::from_input(Capability::Embedding, &malicious)
            .is_err()
    );
    Ok(())
}

#[test]
fn scribe_cannot_consume_arbitrary_pipeline_bindings() {
    use crate::application::ports::models::Workload;
    let permits = |operation, slot| Workload::Scribe.permits(operation, slot);
    assert!(permits(Capability::Generation, "scribe.generation"));
    assert!(permits(Capability::Embedding, "entity.embedding"));
    assert!(permits(Capability::Embedding, "document.embedding"));
    assert!(permits(Capability::Reranking, "document.reranking"));
    assert!(permits(Capability::Scientific, "document.privacy"));
    assert!(!permits(Capability::Generation, "document.privacy"));
    assert!(!permits(Capability::Scientific, "pipeline.slot"));
    assert!(
        !Workload::Vision.permits(Capability::Scientific, "document.privacy")
    );
    assert!(
        !Workload::Vision.permits(Capability::Generation, "document.privacy")
    );
    assert!(!permits(Capability::Reranking, "entity.embedding"));
    assert!(!permits(Capability::Embedding, "pipeline.slot"));
    assert!(!permits(Capability::Vision, "scribe.generation"));
    assert!(Workload::Vision.permits(Capability::Embedding, "pipeline.slot"));
}

#[test]
fn text_providers_accept_only_text_and_preserve_usage_contracts() -> Result<()>
{
    let plan = crate::application::usecases::embedding::tests::fixture_plan()?;
    let request = json!({"messages":[{"role":"user","content":"sample"}],"temperature":0.0,"max_tokens":20});
    for protocol in ["openai_chat", "mistral_chat"] {
        let call = || Invocation::new(&plan, protocol, request.clone());
        let outbound = call()?;
        assert_eq!(outbound.path, "chat/completions");
        assert_eq!(
            outbound.body,
            json!({"model":"small","messages":[{"role":"user","content":"sample"}],"temperature":0.0,"max_tokens":20})
        );
        for content in [
            json!("answer"),
            json!([{"type":"text","text":"an"},{"type":"text","text":"swer"}]),
        ] {
            let response = json!({"choices":[{"index":0,"message":{"role":"assistant","content":content}}]});
            assert_eq!(
                call()?.output(&plan, &response)?,
                json!({"text":"answer"})
            );
        }
        let mixed = json!({"choices":[{"message":{"content":[{"type":"text","text":"answer"},{"type":"tool_call"}]}}]});
        assert!(call()?.output(&plan, &mixed).is_err());
    }
    Ok(())
}

#[test]
fn provider_vectors_use_the_admitted_role_and_preserve_ordinals() -> Result<()>
{
    use crate::application::usecases::embedding::tests::{
        fixture_plan, fixture_profile,
    };
    let mut plan = fixture_plan()?;
    plan.execution.capability = Capability::Embedding;
    plan.definition.max_batch = 2;
    plan.embedding_profile = Some(fixture_profile(2, "r1")?);
    plan.query = Some(galadril_registry::domain::models::ModelRoute {
        execution: plan.execution.clone(),
        definition: plan.definition.clone(),
        target: plan.target.clone(),
    });
    for query in [true, false] {
        let role = if query { "query" } else { "index" };
        let texts = [format!("{role}a"), format!("{role}b")];
        for protocol in
            ["openai_embeddings", "mistral_embeddings", "cohere_embed"]
        {
            let call = Invocation::new(
                &plan,
                protocol,
                json!({"texts":["a","b"],"query":query,"purpose":"document"}),
            )?;
            let response = if protocol == "cohere_embed" {
                assert_eq!(call.path, "embed");
                assert_eq!(
                    call.body,
                    json!({"model":format!("example-{role}"),"texts":texts,
                    "input_type":if query{"search_query"}else{"search_document"},"embedding_types":["float"]})
                );
                json!({"embeddings":{"float":[[1.,0.],[0.,2.]]}})
            } else {
                assert_eq!(call.path, "embeddings");
                assert_eq!(
                    call.body,
                    json!({"model":format!("example-{role}"),"input":texts})
                );
                json!({"data":[{"index":1,"embedding":[0.,2.]},{"index":0,"embedding":[1.,0.]}]})
            };
            let output = call.output(&plan, &response)?;
            assert_eq!(
                output.get("vectors"),
                Some(&json!([[1., 0.], [0., 1.]]))
            );
        }
    }
    Ok(())
}

#[test]
fn rerank_preserves_duplicate_inputs_and_reports_every_index() -> Result<()> {
    let mut plan =
        crate::application::usecases::embedding::tests::fixture_plan()?;
    plan.execution.capability = Capability::Reranking;
    plan.definition.max_batch = 2;
    for protocol in ["cohere_rerank", "vllm_rerank"] {
        let call = Invocation::new(
            &plan,
            protocol,
            json!({"query":"test","documents":["a","a"]}),
        )?;
        assert_eq!(call.path, "rerank");
        assert_eq!(
            call.body,
            json!({"model":"small","query":"test","documents":["a","a"],"top_n":2})
        );
        let response = json!({"results":[{"index":1,"relevance_score":0.9},{"index":0,"relevance_score":0.2}]});
        assert_eq!(
            call.output(&plan, &response)?.get("scores"),
            Some(&json!([0.2, 0.9]))
        );
    }
    Ok(())
}

#[test]
fn http_generation_requires_objects_and_explicit_valid_settings() -> Result<()>
{
    let plan = crate::application::usecases::embedding::tests::fixture_plan()?;
    let messages = json!([{"role":"user","content":"test"}]);
    for input in [
        json!([messages, 32, 1.0]),
        json!({"messages":[["user","test"]]}),
        json!({"messages":messages,"temperature":null}),
        json!({"messages":messages,"max_tokens":plan.definition.context + 1}),
        json!({"messages":messages,"max_tokens":null}),
        json!({"messages":messages,"temperature":2.1}),
    ] {
        assert!(Invocation::new(&plan, "galadril_http", input).is_err());
    }
    Ok(())
}

#[test]
fn http_contracts_are_bounded_in_both_directions() -> Result<()> {
    let mut plan =
        crate::application::usecases::embedding::tests::fixture_plan()?;
    plan.definition.max_batch = 1;
    for (capability, input, bad_input, output, bad_output) in [
        (
            Capability::Generation,
            json!({"messages":[{"role":"user","content":"hi"}]}),
            json!({"messages":[{"role":"tool","content":"hi"}]}),
            json!({"text":"ok"}),
            json!({"text":""}),
        ),
        (
            Capability::Vision,
            json!({"image":"AA==","instruction":"describe"}),
            json!({"image":"","instruction":"describe"}),
            json!({"description":"ok"}),
            json!({"description":"x".repeat(16_385)}),
        ),
        (
            Capability::Ocr,
            json!({"image":"AA==","language":null}),
            json!({"image":"AA==","language":"x".repeat(33)}),
            json!({"lines":[]}),
            json!({"lines":vec!["x";4097]}),
        ),
        (
            Capability::Transcription,
            json!({"audio":"AA==","format":"wav"}),
            json!({"audio":"AA==","format":"aac"}),
            json!({"transcript":""}),
            json!({"transcript":4}),
        ),
        (
            Capability::Forecast,
            json!({"observations":[0,1],"horizon":2}),
            json!({"observations":[0,1],"horizon":4097}),
            json!({"predictions":[2,3]}),
            json!({"predictions":[2]}),
        ),
        (
            Capability::Scientific,
            json!({"features":[[0,1]]}),
            json!({"features":[[0],[1]]}),
            json!({"results":[[2]]}),
            json!({"results":[["NaN"]]}),
        ),
    ] {
        plan.execution.capability = capability;
        let new = |value| Invocation::new(&plan, "galadril_http", value);
        assert!(new(bad_input).is_err());
        let mut excess = input.clone();
        excess
            .as_object_mut()
            .context("Expected object")?
            .insert("extra".into(), json!(1));
        assert!(new(excess).is_err());
        for body in [
            json!({"output":bad_output}),
            json!({"output":null}),
            json!({"output":output,"execution":{}}),
        ] {
            assert!(new(input.clone())?.output(&plan, &body).is_err());
        }
        let call = new(input)?;
        assert_eq!(call.path, "execute");
        assert_eq!(call.body.get("model"), Some(&json!("small")));
        assert_eq!(
            call.output(
                &plan,
                &json!({"output":output,"usage":{"total_tokens":1}})
            )?,
            output
        );
    }
    Ok(())
}

#[test]
fn http_scores_are_bound_to_the_contract() -> Result<()> {
    let mut plan =
        crate::application::usecases::embedding::tests::fixture_plan()?;
    plan.execution.capability = Capability::Reranking;
    let new = |docs: Value| {
        Invocation::new(
            &plan,
            "galadril_http",
            json!({"query":"x","documents":docs}),
        )
    };
    assert!(new(json!(["a", "b"])).is_err());
    let read = |output: Value| {
        new(json!(["a"]))?.output(&plan, &json!({"output":output}))
    };
    assert_eq!(
        read(json!({"scores":[0.5]}))?,
        json!({"scores":[0.5],"profile_id":plan.execution.contract_sha256})
    );
    for invalid in [
        json!({"scores":[0.5],"profile_id":"other"}),
        json!({"scores":[]}),
        json!({"scores":[null]}),
        json!({"scores":[-0.1]}),
        json!({"scores":[1.01]}),
        json!({"scores":[0,1]}),
    ] {
        assert!(read(invalid).is_err());
    }
    Ok(())
}

#[test]
fn http_vectors_use_the_effective_encoder_and_reject_foreign_proof()
-> Result<()> {
    use crate::application::usecases::embedding::tests::{
        fixture_plan, fixture_profile,
    };
    let mut plan = fixture_plan()?;
    plan.execution.capability = Capability::Embedding;
    let profile = fixture_profile(2, "r1")?;
    plan.embedding_profile = Some(profile.clone());
    let mut execution = plan.execution.clone();
    execution.model = "example-query".into();
    plan.query = Some(galadril_registry::domain::models::ModelRoute {
        execution,
        definition: plan.definition.clone(),
        target: plan.target.clone(),
    });
    plan.definition.max_batch = 2;
    let new = |input| Invocation::new(&plan, "galadril_http", input);
    for invalid in [
        json!({"texts":["a","b"],"query":true}),
        json!({"texts":["a"],"images":["AA=="],"query":true}),
        json!({"texts":["a"],"execution_id":profile.index().execution_id(),"query":true}),
        json!({"texts":["a"],"purpose":"entity"}),
    ] {
        assert!(new(invalid).is_err());
    }
    let input = json!({"texts":["x"],"query":true});
    let call = new(input.clone())?;
    assert_eq!(call.body.get("model"), Some(&json!("example-query")));
    assert_eq!(call.body.pointer("/input/texts"), Some(&json!(["queryx"])));
    let output =
        call.output(&plan, &json!({"output":{"vectors":[[3.,0.]]}}))?;
    assert_eq!(
        output,
        json!({"vectors":[[1.,0.]],"profile_id":profile.query().execution_id(),"encoder":profile.query()})
    );
    for invalid in [
        json!({"vectors":[[1,0]],"encoder":profile.index()}),
        json!({"vectors":[[1,0]],"profile_id":"other"}),
        json!({"vectors":[[1]]}),
        json!({"vectors":[[0,0]]}),
        json!({"vectors":[[1e308,1e308]]}),
        json!({"vectors":[[1,0],[1,0]]}),
    ] {
        assert!(
            new(input.clone())?
                .output(&plan, &json!({"output":invalid}))
                .is_err()
        );
    }
    Ok(())
}
