//! Pipeline graph checks remain independent of GOL language semantics.

use anyhow::{Result, bail};
use galadril_registry::semantics::validate_pipeline;
use serde_json::json;

#[test]
fn pipeline_rejects_cycles_and_missing_ontology_bindings() -> Result<()> {
    let definition = json!({
        "name": "daily",
        "sources": [{"id":"source"}],
        "pipeline": [
            {"step":"a","type":"resolve","input_from":["b"],"params":{"ontology_id":"people"}},
            {"step":"b","type":"sink","input_from":["a"]}
        ]
    });

    let Err(error) = validate_pipeline(&definition, &[]) else {
        bail!("cycle accepted");
    };
    assert!(error.to_string().contains("pipeline_cycle"));
    assert!(error.to_string().contains("missing_ontology_binding"));
    Ok(())
}

#[test]
fn pipeline_reports_duplicate_invalid_and_dangling_nodes() -> Result<()> {
    let definition = json!({
        "sources": [{"id":"source"}, {"id":"source"}],
        "pipeline": [
            {"step":"source","type":"unsupported","input_from":["missing"]},
            {"step":"infer","type":"inference","input_from":["source"]}
        ]
    });

    let Err(error) = validate_pipeline(&definition, &[]) else {
        bail!("invalid pipeline accepted");
    };
    let message = error.to_string();
    for issue in [
        "duplicate_pipeline_node",
        "invalid_step_type",
        "missing_inference_model",
        "dangling_pipeline_dependency",
    ] {
        assert!(message.contains(issue), "missing issue: {issue}");
    }
    Ok(())
}

#[test]
fn partition_inference_requires_an_explicit_gol_projection() {
    let definition = json!({
        "sources":[{"id":"source"}],
        "pipeline":[{"step":"estimate","type":"inference","input_from":["source"],
         "model":"extension.Estimator","params":{"partition":{"axes":[]}}}]
    });
    assert!(validate_pipeline(&definition, &[]).is_err());
}

fn partition_pipeline(plan: &serde_json::Value) -> serde_json::Value {
    json!({
        "sources":[{"id":"source"}],
        "pipeline":[{
            "step":"estimate", "type":"inference", "input_from":["source"],
            "model":"extension.Estimator", "ontology_required":true,
            "params":{
                "gol_symbol_key":"analysis::Sample",
                "gol_transfer_symbol_key":"analysis::Report",
                "partition":plan
            }
        }]
    })
}

fn validate_plan(plan: &serde_json::Value) -> Result<Vec<String>> {
    let binding = galadril_registry::semantics::PipelineBinding {
        block_id: "estimate",
        ontology_id: "analysis",
    };
    validate_pipeline(&partition_pipeline(plan), &[binding])
}

#[test]
fn causal_inputs_pin_a_signed_node_under_an_ontology_binding() -> Result<()> {
    let binding = [galadril_registry::semantics::PipelineBinding {
        block_id: "consume",
        ontology_id: "analysis",
    }];
    let graph = |bound: bool, input: &serde_json::Value| {
        json!({
            "sources":[{"id":"clock"}],
            "pipeline":[{"step":"consume","type":"causal","input_from":["clock"],
                "ontology_required":bound,
                "params":{"partition_input":input}}]
        })
    };
    let input = json!({
        "pipeline":"producer","step":"estimate","revision":"published",
        "run_id":"d".repeat(64),"node":"a".repeat(32),
        "tick_unit":"ms","alias":"upstream"
    });
    validate_pipeline(&graph(true, &input), &binding)?;
    for (measurement, expected) in [
        (json!({"table":"summary","columns":["total","units"]}), true),
        (json!({"table":"summary","columns":[]}), false),
        (
            json!({"table":"summary","columns":["units","units"]}),
            false,
        ),
        (json!({"table":"summary","columns":["total.score"]}), false),
        (
            json!({"table":"summary","columns":["total"],"sql":"*"}),
            false,
        ),
        (json!({"table":"summary.bad","columns":["total"]}), false),
    ] {
        let mut selected = input.clone();
        let Some(fields) = selected.as_object_mut() else {
            bail!("Expected selector")
        };
        fields.insert("measurement".into(), measurement);
        assert_eq!(
            validate_pipeline(&graph(true, &selected), &binding).is_ok(),
            expected
        );
    }
    for (history, expected) in [
        (json!([]), true),
        (
            json!((0..31).map(|id| format!("{id:064x}")).collect::<Vec<_>>()),
            true,
        ),
        (
            json!((0..32).map(|id| format!("{id:064x}")).collect::<Vec<_>>()),
            false,
        ),
        (json!(["d".repeat(64)]), false),
        (json!(["b".repeat(64), "b".repeat(64)]), false),
        (json!(["B".repeat(64)]), false),
        (json!(["latest"]), false),
        (json!(null), false),
    ] {
        let mut selected = input.clone();
        let Some(fields) = selected.as_object_mut() else {
            bail!("Expected a selector");
        };
        fields.insert("previous_runs".into(), history);
        assert_eq!(
            validate_pipeline(&graph(true, &selected), &binding).is_ok(),
            expected
        );
    }
    assert!(validate_pipeline(&graph(false, &input), &binding).is_err());
    assert!(validate_pipeline(&graph(true, &input), &[]).is_err());
    for (field, invalid) in [
        ("pipeline", ""),
        ("revision", " "),
        ("node", "other"),
        ("run_id", "latest"),
        ("tick_unit", "minutes"),
        ("alias", "a.b"),
        ("tenant", "foreign"),
    ] {
        let mut malformed = input.clone();
        let Some(fields) = malformed.as_object_mut() else {
            bail!("Expected a selector");
        };
        fields.insert(field.to_owned(), json!(invalid));
        assert!(
            validate_pipeline(&graph(true, &malformed), &binding).is_err()
        );
    }
    Ok(())
}

#[test]
fn composed_axes_require_an_ontology_binding() -> Result<()> {
    let plan = json!({
        "version":"1",
        "features":["x","_y"],
        "axes":[
            {"kind":"category","field":"tag"},
            {"kind":"hierarchy","field":"parent"},
            {"kind":"relation","field":"links"},
            {"kind":"grid","field":"y","longitude":"x","width":5},
            {"kind":"h3","field":"lat","longitude":"lon","resolution":15},
            {"kind":"time","field":"t","width":16,"stride":1}
        ],
        "policy":{"loss":0.0,"uncertainty":1,"heterogeneity":null,"min_samples":16384},
        "workers":8,"batch":64,"budget":512,
        "overrides":{"0123456789abcdef0123456789abcdef":"split"}
    });
    assert!(validate_pipeline(&partition_pipeline(&plan), &[]).is_err());
    assert_eq!(validate_plan(&plan)?, ["source", "estimate"]);
    Ok(())
}

#[test]
fn time_windows_cover_ticks_at_most_sixteen_times() {
    for width in 1..=35 {
        for stride in 1..=9 {
            let plan = json!({
                "version":"1","features":["x"],
                "axes":[{"kind":"time","field":"t","width":width,"stride":stride}]
            });
            let multiplicity =
                (0..width).filter(|tick| tick % stride == 0).count();
            let covers = (0..stride).all(|tick| tick < width);
            assert_eq!(
                validate_plan(&plan).is_ok(),
                covers && multiplicity <= 16
            );
        }
    }
}

#[test]
fn invalid_axes_are_rejected_before_publication() {
    for axis in [
        json!({"kind":"category","field":"a.b"}),
        json!({"kind":"other","field":"a"}),
        json!({"kind":{"category": null},"field":"a"}),
        json!({"kind":"category","field":"a","resolution":0}),
        json!({"kind":"relation","field":"a","width":1}),
        json!({"kind":"h3","field":"a","longitude":"b","resolution":16}),
        json!({"kind":"h3","field":"a","longitude":"a","resolution":0}),
        json!({"kind":"h3","field":"a","resolution":0}),
        json!({"kind":"grid","field":"a","longitude":"b","width":1,"stride":1}),
        json!({"kind":"time","field":"a","width":0}),
        json!({"kind":"time","field":"a","width":9_007_199_254_740_993_u64}),
        json!({"kind":"time","field":"a","width":1,"origin":0}),
    ] {
        let plan = json!({"version":"1","features":["x"],"axes":[axis]});
        assert!(validate_plan(&plan).is_err(), "accepted {axis}");
    }
}

#[test]
fn forecast_tick_can_be_separate_from_axes_and_features() -> Result<()> {
    for (horizon, step) in [(1, 1_u64), (512, 9_007_199_254_740_992)] {
        let plan = json!({
            "version":"1","features":["x"],
            "axes":[{"kind":"category","field":"tag"},{"kind":"hierarchy","field":"region"}],
            "crossed":true,
            "forecast":{"tick":"observed_at","horizon":horizon,"step":step},
            "policy":{"interval_width":0.25}
        });
        assert_eq!(validate_plan(&plan)?, ["source", "estimate"]);
    }
    Ok(())
}

#[test]
fn invalid_forecast_contracts_are_rejected() {
    for forecast in [
        json!({"tick":"t","horizon":0,"step":1}),
        json!({"tick":"t","horizon":513,"step":1}),
        json!({"tick":"t","horizon":1.5,"step":1}),
        json!({"tick":"t","horizon":1,"step":0}),
        json!({"tick":"t","horizon":1,"step":9_007_199_254_740_993_u64}),
        json!({"tick":"t","horizon":1,"step":"1"}),
        json!({"tick":"a.b","horizon":1,"step":1}),
        json!({"tick":"t","horizon":1,"step":1,"unknown":0}),
        json!({"tick":"t","step":1}),
        json!({"tick":"t","horizon":1}),
        json!({"horizon":1,"step":1}),
        json!(["t", 1, 1]),
    ] {
        let plan = json!({
            "version":"1","features":["x"],
            "axes":[{"kind":"category","field":"tag"}],
            "forecast":forecast
        });
        assert!(validate_plan(&plan).is_err(), "accepted {forecast}");
    }
}

#[test]
fn discovery_supports_defaults_and_bounded_scalar_parameters() -> Result<()> {
    let parameters = (0..16)
        .map(|index| (format!("p{index}"), json!(index)))
        .collect::<serde_json::Map<_, _>>();
    for discovery in [
        json!({"series":"unit"}),
        json!({"series":"unit","parameters":parameters,"max_axes":12,"max_depth":1}),
        json!({"series":"unit","parameters":{"flag":false,"quantity":-2.25,"name":"é".repeat(128)},"alpha":0.001}),
    ] {
        let plan = json!({
            "version":"1","features":["x"],
            "axes":[{"kind":"category","field":"tag"}],
            "discovery":discovery,
            "forecast":null,"crossed":false,"policy":{"min_samples":4}
        });
        validate_plan(&plan)?;
    }
    Ok(())
}

#[test]
fn discovery_rejects_malformed_parameters_and_incompatible_modes() {
    let parameters = (0..17)
        .map(|index| (format!("p{index}"), json!(index)))
        .collect::<serde_json::Map<_, _>>();
    for discovery in [
        json!({}),
        json!({"series":"a.b"}),
        json!({"series":"id","parameters":parameters}),
        json!({"series":"id","parameters":{"a.b":true}}),
        json!({"series":"id","parameters":{"key":"é".repeat(129)}}),
        json!({"series":"id","parameters":{"key":""}}),
        json!({"series":"id","parameters":{"key":null}}),
        json!({"series":"id","parameters":{"key":[]}}),
        json!({"series":"id","parameters":{"key":{}}}),
        json!({"series":"id","parameters":null}),
        json!({"series":"id","alpha":0}),
        json!({"series":"id","alpha":1}),
        json!({"series":"id","alpha":"0.05"}),
        json!({"series":"id","max_axes":13}),
        json!({"series":"id","max_depth":0}),
        json!({"series":"id","max_depth":true}),
        json!({"series":"id","extra":1}),
    ] {
        let plan = json!({
            "version":"1","features":["x"],
            "axes":[{"kind":"category","field":"tag"}],
            "discovery":discovery
        });
        assert!(validate_plan(&plan).is_err(), "accepted {discovery}");
    }
    for (crossed, forecast, policy) in [
        (true, json!(null), json!({})),
        (false, json!({"tick":"t","horizon":1,"step":1}), json!({})),
        (false, json!(null), json!({"loss":0})),
    ] {
        let plan = json!({
            "version":"1","features":["x"],
            "axes":[{"kind":"category","field":"tag"},{"kind":"hierarchy","field":"region"}],
            "discovery":{"series":"unit"},"forecast":forecast,"crossed":crossed,"policy":policy
        });
        assert!(validate_plan(&plan).is_err());
    }
}

#[test]
fn discovery_axes_are_distinct_after_normalizing_nulls() {
    let plan = json!({
        "version":"1","features":["x"],
        "axes":[{"kind":"category","field":"tag"},{"kind":"category","field":"tag","width":null}],
        "discovery":{"series":"unit"}
    });
    assert!(validate_plan(&plan).is_err());
}

#[test]
fn scheduled_discovery_requires_a_durable_and_an_investigation_route()
-> Result<()> {
    use galadril_registry::authoring::validate_executable;

    let graph = |investigate: &serde_json::Value,
                 discovery: &serde_json::Value,
                 sink: bool,
                 consumer: &str| {
        let steps = vec![
            json!({
                "step":"detect","type":"inference","input_from":[],
                "model":"extension.Detector","ontology_required":true,
                "params":{
                    "trigger":"cron","cron":"0 * * * *","investigate":investigate,
                    "gol_symbol_key":"analysis::Sample",
                    "gol_transfer_symbol_key":"analysis::Report",
                    "partition":{"version":"1","features":["x"],"discovery":discovery,
                        "axes":[{"kind":"category","field":"group"}]}
                }
            }),
            json!({
                "step":"persist","type":"sink","input_from":["detect"],
                "ontology_required":sink,"connector":"postgres","capability_id":null,
                "params":{"gol_event_symbol_key":"analysis::Report"}
            }),
            json!({
                "step":"follow","type":"forward","input_from":[consumer]
            }),
        ];
        json!({"name":"analysis","sources":[],"pipeline":steps})
    };
    let discovery = json!({"series":"unit"});
    validate_executable(&graph(&json!(true), &discovery, true, "detect"))?;
    validate_executable(&graph(&json!(false), &discovery, true, "persist"))?;
    for (path, replacement) in [
        (
            "/pipeline/1/params/gol_event_symbol_key",
            json!("analysis::Other"),
        ),
        (
            "/pipeline/1/params",
            json!({"trigger":"on_demand","gol_event_symbol_key":"analysis::Report"}),
        ),
        ("/pipeline/0/params/cron", json!(" ")),
        ("/pipeline/1/capability_id", json!("core.output.eskg")),
    ] {
        let mut invalid = graph(&json!(true), &discovery, true, "detect");
        let Some(value) = invalid.pointer_mut(path) else {
            bail!("Missing graph field");
        };
        *value = replacement;
        assert!(validate_executable(&invalid).is_err());
    }
    for invalid in [
        graph(&json!(true), &discovery, false, "detect"),
        graph(&json!(true), &discovery, true, "persist"),
        graph(&json!(true), &json!(null), true, "detect"),
        graph(&json!("yes"), &discovery, true, "detect"),
    ] {
        assert!(validate_executable(&invalid).is_err());
    }
    Ok(())
}

#[test]
fn invalid_partition_limits_cannot_be_ignored() -> Result<()> {
    for (name, value) in [
        ("workers", json!(9)),
        ("workers", json!(null)),
        ("budget", json!(0)),
        ("batch", json!(1.5)),
        ("batch", json!(true)),
        ("features", json!(["x", "x"])),
        ("features", json!(["9x"])),
        ("features", json!(["x".repeat(129)])),
        ("policy", json!({"loss":-1})),
        ("policy", json!({"interval_width":-0.1})),
        ("policy", json!({"interval_width":"1"})),
        ("crossed", json!(true)),
        ("crossed", json!(0)),
        ("crossed", json!(null)),
        ("policy", json!({"min_samples":0})),
        ("policy", json!({"uncertainty":"1"})),
        ("policy", json!({"anything":0})),
        ("overrides", json!({"abc":"split"})),
        (
            "overrides",
            json!({"0123456789abcdef0123456789abcdef":"drop"}),
        ),
        ("script", json!("untrusted")),
    ] {
        let mut plan = json!({
            "version":"1","features":["x"],
            "axes":[{"kind":"category","field":"area"}]
        });
        let Some(fields) = plan.as_object_mut() else {
            bail!("invalid test plan");
        };
        fields.insert(name.to_owned(), value);
        assert!(validate_plan(&plan).is_err(), "accepted invalid {name}");
    }
    Ok(())
}

#[test]
fn study_requires_native_binding_and_declared_response() -> Result<()> {
    let binding = [galadril_registry::semantics::PipelineBinding {
        block_id: "consume",
        ontology_id: "analysis",
    }];
    let graph = |bound: bool, outcome: &str, version: u8| {
        json!({
            "sources":[{"id":"clock"}],
            "pipeline":[{"step":"consume","type":"causal","input_from":["clock"],
                "ontology_required":bound,
                "params":{"amarth_target_outcome":outcome,"gol_state_symbol_key":"analysis::CausalRun",
                    "gol_transfer_symbol_key":"analysis::Observation",
                    "investigation":{"version":version,"variables":[{"name":"x","feature":"Measure.x"},{"name":"y","feature":"Measure.y"}],
                    "graphs":[],"treatment":"x","outcome":"y","control":0,"intervention":1}}}]
        })
    };
    validate_pipeline(&graph(true, "Measure.y", 1), &binding)?;
    assert!(validate_pipeline(&graph(false, "Measure.y", 1), &[]).is_err());
    assert!(
        validate_pipeline(&graph(true, "Measure.other", 1), &binding).is_err()
    );
    assert!(
        validate_pipeline(&graph(true, "Measure.y", 2), &binding).is_err()
    );
    Ok(())
}

fn scenario_graph(connector: &str, mutable: bool) -> serde_json::Value {
    json!({
        "sources":[{"id":"samples","parser":"text"}],
        "pipeline":[
            {"type":"inference","step":"simulate","model":"estimator","input_from":["samples"],"ontology_required":true,
             "params":{"partition":{"features":["x"],"version":"1","axes":[{"kind":"category","field":"tag"}]},
                "gol_symbol_key":"analysis::Input","gol_transfer_symbol_key":"analysis::Result",
                "scenario":{"version":1,"seed":7,"workers":1,"budget":64,"replications":2,"horizon":2,
                    "variables":[{"name":"x","field":"x","mutable":mutable,"min":0,"max":10}],
                    "observe":["x"],
                    "stages":[{"id":"next","method":"model","version":"1","inputs":{"x":"x"},"outputs":{"result":"x"},"options":{}}],
                    "variants":[{"name":"stress","changes":[{"variable":"x","value":4}]}]}}},
            {"type":"sink","step":"archive","connector":connector,"input_from":["simulate"],"ontology_required":true,
             "params":{"gol_event_symbol_key":"analysis::Result","gol_symbol_key":"analysis::Result","gol_transfer_symbol_key":"analysis::Result"}}
        ]
    })
}

#[test]
fn scenarios_require_an_isolated_bound_reporting_graph() -> Result<()> {
    use galadril_registry::semantics::validate_pipeline_structure;
    let valid = scenario_graph("postgres", true);
    validate_pipeline_structure(&valid)?;
    let parent = json!({"sources":[{"id":"live"}],"pipeline":[{"step":"send","type":"pipeline","input_from":["live"],"pipeline_ref":{"pipeline_id":"child","revision_id":"a".repeat(32),"input_source":"samples"}}]});
    let linked = std::collections::BTreeMap::from([(
        ("child".to_owned(), "a".repeat(32)),
        valid.clone(),
    )]);
    assert!(
        galadril_registry::composition::compile(
            "root",
            &"b".repeat(32),
            &parent,
            &linked
        )
        .is_err()
    );
    let plan = valid
        .pointer("/pipeline/0/params/scenario")
        .ok_or_else(|| anyhow::anyhow!("missing plan"))?;
    for (metric, expected) in [
        ("location", true),
        ("process_2.wait", true),
        ("_estimate", true),
        ("", false),
        (".value", false),
        ("2value", false),
        ("source/secret", false),
        ("bad name", false),
        (&"a".repeat(257), false),
    ] {
        let mut measured = valid.clone();
        *measured
            .pointer_mut("/pipeline/0/params/scenario/variables/0")
            .ok_or_else(|| anyhow::anyhow!("missing variable"))? = json!({"name":"x","metric":metric,"mutable":true,"min":0,"max":10});
        assert_eq!(
            validate_pipeline_structure(&measured).is_ok(),
            expected,
            "metric {metric}"
        );
    }
    let mut executed = plan.clone();
    executed
        .as_object_mut()
        .ok_or_else(|| anyhow::anyhow!("object"))?
        .insert("levels".into(), json!([0]));
    *executed
        .pointer_mut("/variables/0/min")
        .ok_or_else(|| anyhow::anyhow!("min"))? = json!(0.0);
    *executed
        .pointer_mut("/variants/0/changes/0/value")
        .ok_or_else(|| anyhow::anyhow!("change"))? = json!(6.0);
    galadril_registry::semantics::validate_scenario_result(plan, &executed)?;
    for (path, value) in [
        ("/stages/0/method", json!("unpublished")),
        ("/variables/0/min", json!(-1)),
        ("/seed", json!(8)),
        ("/variants/0/changes/0/value", json!(12)),
    ] {
        let mut tampered = executed.clone();
        *tampered
            .pointer_mut(path)
            .ok_or_else(|| anyhow::anyhow!("path"))? = value;
        assert!(
            galadril_registry::semantics::validate_scenario_result(
                plan, &tampered
            )
            .is_err()
        );
    }
    let check = |changes: serde_json::Value| {
        galadril_registry::semantics::validate_scenario_replay(
            plan,
            &json!({"variants":[{"name":"branch","changes":changes}]}),
        )
    };
    check(
        json!([{"variable":"x","value":2,"until":1},{"variable":"x","value":4,"at":2}]),
    )?;
    for changes in [
        json!([{"variable":"other","value":1}]),
        json!([{"variable":"x","value":11}]),
        json!([{"variable":"x","value":1,"method":"changed"}]),
        json!([{"variable":"x","value":1,"at":3}]),
        json!([{"variable":"x","value":1,"when":{"variable":"x","op":"other","threshold":2}}]),
        json!([{"variable":"x","value":1},{"variable":"x","value":2,"until":1}]),
    ] {
        assert!(check(changes).is_err());
    }
    assert!(
        validate_pipeline_structure(&scenario_graph("webhook", true)).is_err()
    );
    assert!(
        validate_pipeline_structure(&scenario_graph("postgres", false))
            .is_err()
    );
    for path in ["/pipeline/0", "/pipeline/1"] {
        let mut bad = scenario_graph("postgres", true);
        let Some(node) = bad
            .pointer_mut(path)
            .and_then(serde_json::Value::as_object_mut)
        else {
            bail!("missing block")
        };
        node.insert("capability_id".into(), json!("external"));
        assert!(validate_pipeline_structure(&bad).is_err());
    }
    let mut fanout = scenario_graph("postgres", true);
    let Some(steps) = fanout
        .get_mut("pipeline")
        .and_then(serde_json::Value::as_array_mut)
    else {
        bail!("missing steps")
    };
    steps.push(
        json!({"step":"resolve","type":"resolve","input_from":["simulate"]}),
    );
    assert!(validate_pipeline_structure(&fanout).is_err());
    Ok(())
}

#[test]
fn optimization_requires_bound_levers_and_sealed_objectives() -> Result<()> {
    use galadril_registry::semantics::{
        validate_pipeline_structure, validate_scenario_replay,
        validate_scenario_result,
    };
    let mut graph = scenario_graph("postgres", true);
    let plan = graph
        .pointer_mut("/pipeline/0/params/scenario")
        .ok_or_else(|| anyhow::anyhow!("missing plan"))?;
    let problem = json!({
        "version":1,"solver":"custom","evaluations":3,"validation":4,"batch":4,
        "decisions":[{"name":"load","variable":"x","values":[0,3,7],"costs":[2,1,0]}],
        "objectives":[{"name":"price","direction":"min","measure":{"metric":"cost"}}],
        "constraints":[{"name":"risk","op":"ge","threshold":0.95,"measure":{
            "metric":"x","level":0,"statistic":"success","success":{"op":"le","threshold":4}
        }}]
    });
    plan.as_object_mut()
        .ok_or_else(|| anyhow::anyhow!("object"))?
        .insert("optimization".into(), problem.clone());
    let published = plan.clone();
    validate_pipeline_structure(&graph)?;
    let arms =
        json!([{"name":"stress","changes":[{"variable":"x","value":2}]}]);
    validate_scenario_replay(&published, &json!({"variants":arms}))?;
    assert!(
        validate_scenario_replay(
            &published,
            &json!({"variants":arms,"optimization":problem})
        )
        .is_err()
    );
    let mut executed = published.clone();
    executed
        .pointer_mut("/optimization")
        .and_then(serde_json::Value::as_object_mut)
        .ok_or_else(|| anyhow::anyhow!("problem"))?
        .remove("batch");
    validate_scenario_result(&published, &executed)?;
    for (path, value) in [
        ("/solver", json!("different")),
        ("/constraints/0/threshold", json!(0.1)),
        ("/decisions/0/values", json!([1, 2, 3])),
    ] {
        let mut changed = executed.clone();
        *changed
            .pointer_mut(&format!("/optimization{path}"))
            .ok_or_else(|| anyhow::anyhow!("path"))? = value;
        assert!(validate_scenario_result(&published, &changed).is_err());
    }
    for (path, value) in [
        ("/version", json!(2)),
        ("/evaluations", json!(65)),
        ("/validation", json!(1025)),
        ("/batch", json!(0)),
        ("/solver", json!("module.solver")),
        ("/constraints/0/measure/level", json!(1)),
        ("/constraints/0/measure/statistic", json!("mean")),
        ("/objectives/0/measure/metric", json!("unknown")),
        ("/objectives/0/measure", json!({"metric":"cost","tick":1})),
        ("/objectives/0/direction", json!("unknown")),
        (
            "/objectives/0",
            json!({"name":"goal","direction":"max","target":4,"measure":{"metric":"x"}}),
        ),
        ("/decisions/0/variable", json!("unbound")),
        ("/decisions/0/values", json!([1, 1, 3])),
        ("/decisions/0/values", json!([1, 11, 3])),
        ("/decisions/0/costs", json!([1, 2])),
        ("/decisions/0/costs", json!([1, -1, 0])),
        (
            "/decisions",
            json!([{"name":"a","variable":"x","values":[1]},{"name":"b","variable":"x","values":[2]}]),
        ),
    ] {
        let mut invalid = graph.clone();
        *invalid
            .pointer_mut(&format!(
                "/pipeline/0/params/scenario/optimization{path}"
            ))
            .ok_or_else(|| anyhow::anyhow!("path"))? = value;
        assert!(validate_pipeline_structure(&invalid).is_err(), "{path}");
    }
    Ok(())
}

#[test]
fn signed_optimization_binds_solver_and_validated_choice() -> Result<()> {
    use galadril_registry::semantics::validate_scenario_record;
    let mut graph = scenario_graph("postgres", true);
    let plan = graph
        .pointer_mut("/pipeline/0/params/scenario")
        .ok_or_else(|| anyhow::anyhow!("missing plan"))?;
    let problem = json!({
        "version":1,"validation":4,"decisions":[{"name":"load","variable":"x","values":[0,1]}],
        "objectives":[{"name":"output","measure":{"metric":"x"},"direction":"min"}]
    });
    plan.as_object_mut()
        .ok_or_else(|| anyhow::anyhow!("object"))?
        .insert("optimization".into(), problem);
    let record = json!({"plan":plan,"optimization":{
        "version":1,"solver":{"name":"enumerate","version":"1"},
        "problem":"a".repeat(64),"proof":"b".repeat(64),
        "cardinality":2,"evaluated":2,"work":24,"stochastic":true,
        "candidates":[{"id":"c0","feasible":true},{"id":"c1","feasible":false}],
        "selected":"c0","frontier":["c0"],"validation":{"id":"c0","feasible":true}
    }});
    validate_scenario_record(plan, &record)?;
    assert!(validate_scenario_record(plan, &json!({"plan":plan})).is_err());
    for (path, value) in [
        ("/solver/name", json!("different")),
        ("/evaluated", json!(3)),
        ("/work", json!(65)),
        ("/proof", json!("invalid")),
        ("/selected", json!("c1")),
        ("/validation", json!(null)),
        ("/validation/id", json!("c1")),
        ("/validation/feasible", json!(false)),
    ] {
        let mut invalid = record.clone();
        *invalid
            .pointer_mut(&format!("/optimization{path}"))
            .ok_or_else(|| anyhow::anyhow!("path"))? = value;
        assert!(validate_scenario_record(plan, &invalid).is_err(), "{path}");
    }
    Ok(())
}

#[test]
fn logical_model_slots_cannot_select_an_adapter_or_bypass_disclosure()
-> Result<()> {
    let binding = [galadril_registry::semantics::PipelineBinding {
        block_id: "infer",
        ontology_id: "analysis",
    }];
    let graph = json!({
        "sources":[{"id":"source"}],
        "pipeline":[{"step":"infer","type":"inference","input_from":["source"],
            "model_requirement":{"slot":"documents.summary","capability":"generation"},
            "model":null,"artifact_path":null,"capability_id":null,
            "capability_version":null,"capability_binding":null,
            "branches":{},"routing":null,"pipeline_ref":null,"origin":null,
            "ontology_required":true,"params":{"gol_transfer_symbol_key":"analysis::Report"}}]
    });
    validate_pipeline(&graph, &binding)?;
    assert!(validate_pipeline(&graph, &[]).is_err());
    for (field, value) in [
        ("type", json!("resolve")),
        ("model", json!("provider.model")),
        ("endpoint_url", json!("https://example.org")),
        ("provider", json!(null)),
        ("unknown", json!({})),
        ("artifact_path", json!("s3://unapproved")),
        ("capability_id", json!("plugin")),
        ("ontology_required", json!(false)),
        (
            "params",
            json!({"gol_transfer_symbol_key":"analysis::Report","endpoint":"https://example.org"}),
        ),
        (
            "model_requirement",
            json!({"slot":"../private","capability":"generation"}),
        ),
        (
            "model_requirement",
            json!({"slot":"summary","capability":"run"}),
        ),
        (
            "model_requirement",
            json!({"slot":"summary","capability":"generation","key":"value"}),
        ),
    ] {
        let mut bad = graph.clone();
        let Some(step) = bad
            .pointer_mut("/pipeline/0")
            .and_then(serde_json::Value::as_object_mut)
        else {
            bail!("missing step");
        };
        step.insert(field.to_owned(), value);
        assert!(validate_pipeline(&bad, &binding).is_err(), "{field}");
    }
    Ok(())
}

#[test]
fn rejects_direct_retrieval_models_before_publication() {
    for selector in [
        json!({"model":"qwen_embedding"}),
        json!({"model":" qwen_embedding "}),
        json!({"model":"bge_m3"}),
        json!({"model":"bge_reranker_v2_m3"}),
        json!({"model":"qwen3_reranker"}),
        json!({"model":"galadril_inference.models.embedding.qwen3.Qwen3EmbeddingModel"}),
        json!({"model":"other","capability_id":"core.model.bge-reranker"}),
    ] {
        let graph = json!({
            "sources":[{"id":"source"}],
            "pipeline":[{"step":"infer","type":"inference","input_from":["source"],
                "model":selector.get("model"),"capability_id":selector.get("capability_id")}]
        });
        assert!(validate_pipeline(&graph, &[]).is_err());
    }
}

#[test]
fn shared_ingestion_contracts_intersect_storage_media_and_published_filters()
-> Result<()> {
    use anyhow::Context;
    use galadril_registry::domain::ingestion::PublishedIngestion;
    let mut definition = json!({
        "sources":[{"id":"files","topic":"raw","parser":"text","group_id":"upload",
            "capability_id":"demo.source.files","capability_version":"1.0.3",
            "content_types":["text/plain"],"match_pattern":"^a/raw/upload/","schema_path":"text.avsc",
            "ingestion_block":"decode","ingestion":{
                "destination":"files", "ontology_id":"demo.upload","symbol_key":"demo.upload::File",
                "max_bytes":2048, "effects":["store","read"],
                "formats":[{"extensions":["txt"],"media_type":"text/plain"}]}}],
        "pipeline":[{"step":"decode","type":"algorithm","input_from":["files"],
            "capability_id":"demo.upload.decode","capability_version":"2.1.0",
            "params":{"gol_transfer_symbol_key":"demo.upload::File"}}]
    });
    let compile = |value: &serde_json::Value| {
        PublishedIngestion::from_pipeline("ingest", &"a".repeat(40), value)
    };
    let mut versioned = definition.clone();
    let writer = versioned
        .pointer_mut("/sources/0")
        .and_then(serde_json::Value::as_object_mut)
        .context("missing writer")?;
    writer.insert(
        "source_schema".into(),
        json!({"fullname":"demo.Report", "sha256":"a".repeat(64)}),
    );
    writer.remove("schema_path");
    assert!(compile(&versioned).is_err());
    let entries = compile(&definition)?;
    let route = entries.first().context("missing route")?;
    for schedule in [
        json!({"trigger":"on_demand"}),
        json!({"trigger":"cron","cron":"0 0 * * *"}),
    ] {
        let mut scheduled = definition.clone();
        scheduled
            .pointer_mut("/pipeline/0/params")
            .and_then(serde_json::Value::as_object_mut)
            .context("params")?
            .extend(schedule.as_object().context("schedule")?.clone());
        assert!(compile(&scheduled).is_err());
        assert!(validate_pipeline(&scheduled, &[]).is_err());
    }
    assert_eq!(
        route.source_capability_id.as_deref(),
        Some("demo.source.files")
    );
    assert_eq!(route.source_capability_version.as_deref(), Some("1.0.3"));
    assert_eq!(route.capability_id.as_deref(), Some("demo.upload.decode"));
    assert_eq!(route.capability_version.as_deref(), Some("2.1.0"));
    let key = "a/raw/upload/aaa/hello.TXT";
    for size in [0, 1, 2, 2047, 2048, 2049, u64::MAX] {
        assert_eq!(
            route.accepts(key, "text/plain", size),
            (1..=2048).contains(&size)
        );
    }
    for bad in [
        "a/raw/other/aaa/hello.txt",
        "a/raw/upload/aaa/hello.txt.pdf",
        "b/raw/upload/aaa/hello.txt",
        "a/raw/upload/../hello.txt",
    ] {
        assert!(!route.accepts(bad, "text/plain", 5));
    }
    assert!(!route.accepts(key, "application/pdf", 5));
    for (field, invalid) in [
        ("/sources/0/ingestion/ontology_id", json!("wrong")),
        ("/sources/0/ingestion/max_bytes", json!(0)),
        ("/sources/0/ingestion_block", json!("unknown")),
        (
            "/sources/0/ingestion/formats/0/extensions",
            json!(["txt", "txt"]),
        ),
        ("/sources/0/ingestion/formats/0/extensions", json!([".txt"])),
        (
            "/sources/0/ingestion/formats/0/media_type",
            json!("application/pdf"),
        ),
        ("/sources/0/ingestion/effects", json!(["https://host"])),
        ("/sources/0/ingestion/effects", json!(["attach"])),
        ("/sources/0/ingestion/effects", json!(["store"])),
        (
            "/sources/0/ingestion/effects",
            json!(["store", "read", "unbound"]),
        ),
        ("/sources/0/schema_path", json!(" ")),
        ("/sources/0/schema_path", json!(null)),
        ("/sources/0/match_pattern", json!("[")),
        ("/sources/0/group_id", json!("../other")),
    ] {
        let mut candidate = definition.clone();
        *candidate.pointer_mut(field).context("field")? = invalid;
        assert!(compile(&candidate).is_err(), "{field}");
    }
    for params in [json!({}), json!({"gol_transfer_symbol_key":null})] {
        let mut candidate = definition.clone();
        *candidate
            .pointer_mut("/pipeline/0/params")
            .context("parameters")? = params;
        assert!(compile(&candidate).is_err());
        assert!(validate_pipeline(&candidate, &[]).is_err());
    }
    let mut fan_out = definition.clone();
    fan_out
        .get_mut("pipeline")
        .and_then(serde_json::Value::as_array_mut)
        .context("steps")?
        .insert(
            0,
            json!({
                "step":"other","type":"resolve","input_from":["files"],
                "params":{"gol_transfer_symbol_key":"demo.upload::Other"}
            }),
        );
    let selected = compile(&fan_out)?;
    assert_eq!(selected.len(), 1);
    assert_eq!(
        selected.first().context("missing route")?.block_id,
        "decode"
    );
    let mut duplicate = fan_out.clone();
    *duplicate
        .pointer_mut("/pipeline/0/step")
        .context("step name")? = json!("decode");
    *duplicate
        .pointer_mut("/pipeline/0/params/gol_transfer_symbol_key")
        .context("symbol")? = json!("demo.upload::File");
    assert!(compile(&duplicate).is_err());
    let legacy = fan_out
        .pointer_mut("/sources/0")
        .and_then(serde_json::Value::as_object_mut)
        .context("source")?;
    legacy.remove("ingestion");
    legacy.remove("ingestion_block");
    assert!(compile(&fan_out)?.is_empty());
    assert!(validate_pipeline(&fan_out, &[]).is_ok());
    for params in [
        json!({"trigger":"on_demand"}),
        json!({"trigger":"cron","cron":"0 0 * * *"}),
    ] {
        let mut mixed = fan_out.clone();
        *mixed.pointer_mut("/pipeline/0/params").context("params")? = params;
        mixed
            .pointer_mut("/pipeline/1/params")
            .and_then(serde_json::Value::as_object_mut)
            .context("params")?
            .insert("trigger".into(), json!("manual"));
        let streaming = compile(&mixed)?;
        assert_eq!(streaming.len(), 1);
        assert_eq!(
            streaming.first().context("manual route")?.block_id,
            "decode"
        );
    }
    let mut attachment = definition.clone();
    attachment.pointer_mut("/sources/0").and_then(serde_json::Value::as_object_mut).context("source")?.insert("secondary_ingestion".into(),json!({
        "match_pattern":"^a/raw/upload/aaa/attachment-[0-9]+$",
        "contract":{"destination":"files-attachments","ontology_id":"demo.upload","symbol_key":"demo.upload::Attachment",
            "max_bytes":2048,"effects":["attach"],"formats":[{"extensions":["pdf"],"media_type":"application/pdf"}]}
    }));
    let projections = compile(&attachment)?;
    let secondary = projections
        .iter()
        .find(|projection| projection.is_secondary())
        .context("attachment")?;
    assert!(secondary.accepts(
        "a/raw/upload/aaa/attachment-1",
        "application/pdf",
        3
    ));
    assert!(!secondary.accepts(
        "a/raw/upload/aaa/attachment-1",
        "text/plain",
        3
    ));
    for (field, invalid) in [
        ("metadata", json!(["tenant"])),
        ("metadata", json!(["policy"])),
        ("effects", json!(["attach", "read"])),
        ("effects", json!([])),
        (
            "model_requirements",
            json!([{"slot":"document.ocr","capability":"ocr"}]),
        ),
    ] {
        let mut candidate = attachment.clone();
        candidate
            .pointer_mut("/sources/0/secondary_ingestion/contract")
            .and_then(serde_json::Value::as_object_mut)
            .context("contract")?
            .insert(field.into(), invalid);
        assert!(compile(&candidate).is_err(), "{field}");
    }
    let source = definition
        .pointer_mut("/sources/0")
        .and_then(serde_json::Value::as_object_mut)
        .context("source")?;
    source.remove("ingestion");
    source.remove("ingestion_block");
    source.remove("group_id");
    source.remove("content_types");
    let entries = compile(&definition)?;
    let route = entries.first().context("legacy route")?;
    assert_eq!(route.block_id, "decode");
    assert_eq!(route.contract.max_bytes, 768 * 1024);
    assert!(!route.accepts(key, "text/plain", 768 * 1024 + 1));
    assert_eq!(route.contract.symbol_key, "demo.upload::File");
    assert!(route.accepts(key, "text/plain", 5));
    assert!(!route.accepts(key, "application/pdf", 5));
    Ok(())
}

#[test]
fn approved_document_sources_expose_only_declared_formats() -> Result<()> {
    use galadril_registry::domain::ingestion::{
        DOCUMENT_ONTOLOGY, IngestionContract,
    };
    let documents = IngestionContract::documents()?;
    assert_eq!(documents.len(), 3);
    for contract in documents {
        assert_eq!(contract.ontology_id, DOCUMENT_ONTOLOGY);
        assert!(contract.accepts("scan.jpeg", "image/jpeg", 25 * 1024 * 1024));
        assert!(!contract.accepts(
            "scan.jpeg",
            "image/jpeg",
            25 * 1024 * 1024 + 1
        ));
        assert!(!contract.accepts("scan.js", "text/javascript", 123));
        assert!(!contract.accepts("photo.pdf", "image/jpeg", 124));
    }
    Ok(())
}

#[test]
fn explicit_ingestion_cannot_hide_or_override_the_consuming_model()
-> Result<()> {
    use anyhow::Context;
    use galadril_registry::domain::ingestion::PublishedIngestion;
    let definition = json!({
        "sources":[{"id":"files","topic":"raw","parser":"text","group_id":"upload",
            "content_types":["text/plain"],"match_pattern":"^a/raw/upload/","schema_path":"text.avsc",
            "ingestion_block":"describe","ingestion":{
                "destination":"files", "ontology_id":"demo.upload","symbol_key":"demo.upload::File",
                "max_bytes":2048, "effects":["store","read"],
                "formats":[{"extensions":["txt"],"media_type":"text/plain"}]}}],
        "pipeline":[{"step":"describe","type":"inference","input_from":["files"],
            "model_requirement":{"slot":"documents.describe","capability":"generation"},
            "params":{"gol_transfer_symbol_key":"demo.upload::File"}}]
    });
    let compile = |value: &serde_json::Value| {
        PublishedIngestion::from_pipeline("ingest", &"a".repeat(40), value)
    };
    let routes = compile(&definition)?;
    let route = routes.first().context("missing model route")?;
    let request = route
        .contract
        .model_requirements
        .first()
        .context("missing model request")?;
    assert_eq!(request.slot, "documents.describe");
    for (field, invalid) in [
        ("/sources/0/parser", json!("csv")),
        ("/sources/0/parser", json!("unknown")),
        (
            "/pipeline/0/params/gol_transfer_symbol_key",
            json!("demo.upload::Other"),
        ),
    ] {
        let mut candidate = definition.clone();
        *candidate.pointer_mut(field).context("field")? = invalid;
        assert!(compile(&candidate).is_err(), "{field}");
    }
    let mut conflicting = definition;
    conflicting
        .pointer_mut("/sources/0/ingestion")
        .and_then(serde_json::Value::as_object_mut)
        .context("contract")?
        .insert(
            "model_requirements".to_owned(),
            json!([{"slot":"documents.describe","capability":"embedding"}]),
        );
    assert!(compile(&conflicting).is_err());
    Ok(())
}

/// The authoring preview and execution must agree about the single trigger.
/// Attached evidence shares that source without acquiring a trigger of its
/// own.
#[test]
fn isolated_scenario_accepts_only_bound_ingestion_on_its_direct_input()
-> Result<()> {
    use anyhow::Context;
    use galadril_registry::composition::compile_with_stats;
    use galadril_registry::domain::ingestion::PublishedIngestion;
    let mut graph = scenario_graph("postgres", true);
    let primary = json!({
        "destination":"observations","ontology_id":"analysis","symbol_key":"analysis::Result",
        "max_bytes":1048576,"formats":[{"extensions":["txt"],"media_type":"text/plain"}],
        "effects":["store","read"]
    });
    let mut source = json!({
        "id":"samples","parser":"text","topic":"raw","source_kind":"fixture","schema_path":"text.avsc",
        "match_pattern":"^tenant/raw/default/record\\.txt$","group_id":"default",
        "content_types":["text/plain"],"ingestion_block":"simulate","ingestion":primary
    });
    let compile = |root: &serde_json::Value| {
        compile_with_stats(
            "lab",
            "preview",
            root,
            &std::collections::BTreeMap::new(),
        )
    };
    let insert = |root: &mut serde_json::Value,
                  value: serde_json::Value|
     -> Result<()> {
        *root.pointer_mut("/sources/0").context("source")? = value;
        Ok(())
    };
    insert(&mut graph, source.clone())?;
    compile(&graph)?;
    source.as_object_mut().context("missing source")?.insert("secondary_ingestion".into(),json!({
        "match_pattern":"^tenant/raw/default/evidence\\.txt$","contract":{
            "destination":"evidence","ontology_id":"analysis","symbol_key":"analysis::Result",
            "max_bytes":1048576,"formats":[{"extensions":["txt"],"media_type":"text/plain"}],"effects":["attach"]
        }
    }));
    insert(&mut graph, source.clone())?;
    let compiled = compile(&graph)?;
    let routes = PublishedIngestion::from_pipeline(
        "lab",
        &"a".repeat(32),
        &compiled.definition,
    )?;
    assert_eq!(routes.len(), 2);
    assert_eq!(
        routes.iter().filter(|route| !route.is_secondary()).count(),
        1
    );
    for (field, invalid) in [
        ("capability_id", json!("foreign.extension")),
        ("ingestion_block", json!("archive")),
        ("parser", json!("json")),
        ("ingestion", serde_json::Value::Null),
        ("secondary_ingestion", primary),
        ("content_types", json!(["text/html"])),
        ("unreviewed", json!(true)),
    ] {
        let mut changed = source.clone();
        changed
            .as_object_mut()
            .context("source")?
            .insert(field.into(), invalid);
        insert(&mut graph, changed)?;
        assert!(compile(&graph).is_err(), "accepted {field}");
    }
    Ok(())
}
