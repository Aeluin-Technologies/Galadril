use anyhow::Result;
use serde_json::{Value, json};

use super::{parse_definition, validate_definition, validate_template};

fn example() -> Value {
    json!({"version":1,"title":"Readings","sources":[{"id":"obs","label":"Events","grain":"observation","input":{"kind":"events","ids":["event"],"start_ms":0,"end_ms":1000,"fields":["region","reading"]}}],"fields":[{"id":"region","label":"Region","source":"obs","kind":"text"},{"id":"reading","label":"Reading","source":"obs","kind":"decimal","unit":"m"}],"measures":[{"id":"avg","source":"obs","label":"Mean","field":"reading","op":"mean","unit":"m"}],"widgets":[{"id":"pivot","title":"By region","kind":"pivot","rows":["region"],"columns":[],"measures":["avg"]}]})
}

#[test]
fn contracts_reject_unsafe_or_incoherent_semantics() -> Result<()> {
    validate_definition(&example())?;
    for (pointer, replacement) in [
        ("/version", json!(2)),
        ("/sources/0/input", json!({"kind":"raw","key":"any"})),
        ("/sources/0/input/fields", json!(["reading", "reading"])),
        ("/sources/0/input/end_ms", json!(0)),
        ("/fields/0/id", json!("__proto__")),
        ("/fields/1/kind", json!("text")),
        ("/measures/0/op", json!("ratio")),
        ("/measures/0/unit", json!("s")),
        ("/widgets/0/columns", json!(["region"])),
        ("/widgets/0/kind", json!("html")),
    ] {
        let mut bad = example();
        *bad.pointer_mut(pointer)
            .ok_or_else(|| anyhow::anyhow!("unknown pointer"))? = replacement;
        assert!(validate_definition(&bad).is_err(), "{pointer}");
    }
    Ok(())
}

#[test]
fn plugins_cannot_supply_a_live_selector_or_saved_state() -> Result<()> {
    let mut definition = example();
    assert!(validate_template(&definition).is_err());
    let input = definition
        .pointer_mut("/sources/0/input")
        .and_then(Value::as_object_mut)
        .ok_or_else(|| anyhow::anyhow!("input"))?;
    input.retain(|key, _| matches!(key.as_str(), "kind" | "fields"));
    validate_template(&definition)?;
    assert!(validate_definition(&definition).is_err());
    definition
        .as_object_mut()
        .ok_or_else(|| anyhow::anyhow!("definition"))?
        .insert("state".into(), json!({}));
    assert!(validate_template(&definition).is_err());
    Ok(())
}

#[test]
fn saved_ordinals_require_exact_pins_and_bounds() -> Result<()> {
    let mut definition = example();
    let pin = "f".repeat(64);
    definition.as_object_mut().ok_or_else(||anyhow::anyhow!("definition"))?.insert("state".into(),json!({"pins":{"obs":pin},"selections":[{"origin":"pivot","mode":"filter","source":"obs","field":"region","indices":[1]}],"collections":[]}));
    let plan = parse_definition(&definition)?;
    for size in 0..=32 {
        assert_eq!(
            plan.current_state(&[("obs".into(), (pin.clone(), size))].into()),
            size > 1
        );
        assert!(
            !plan.current_state(
                &[("obs".into(), ("a".repeat(64), size))].into()
            )
        );
    }
    Ok(())
}

#[test]
fn joins_need_compatible_targets_and_a_unique_dimension() -> Result<()> {
    let plan = parse_definition(&json!({
      "version":1,"title":"Links",
      "sources":[
        {"id":"facts","label":"Readings","grain":"sample","input":{"kind":"history","ids":["x"],"start_ms":1,"end_ms":4,"fields":["entity"]}},
        {"id":"metadata","label":"Sites","grain":"site","input":{"kind":"history","ids":["y"],"start_ms":1,"end_ms":4,"fields":["site"]}}
      ],
      "fields":[{"id":"entity","source":"facts","kind":"relation","label":"Sample site"},{"id":"site","source":"metadata","kind":"relation","label":"Site"}],
      "relations":[{"id":"owner","from":"entity","to":"site","cardinality":"manyToOne"}],
      "measures":[{"id":"n","source":"facts","label":"Samples","field":"entity","op":"count"}],
      "widgets":[{"id":"table","title":"By site","kind":"pivot","rows":["site"],"columns":[],"measures":["n"]}]
    }))?;
    let bind = |ty: &str, values: &[&str]| {
        plan.check_bindings(&[
        ("facts".into(),json!({"types":{"entity":"Option<Ref<sample::Site>>"},"rows":[{"entity":"one"},{"entity":"one"}]})),
        ("metadata".into(),json!({"types":{"site":ty},"rows":values.iter().map(|id|json!({"site":id})).collect::<Vec<_>>()}))
    ].into())
    };
    bind("Ref<sample::Site>", &["one", "two"])?;
    assert!(bind("Ref<sample::Site>", &["one", "one"]).is_err());
    assert!(bind("Ref<sample::Other>", &["one", "two"]).is_err());
    assert!(bind("String", &["one", "two"]).is_err());
    Ok(())
}

#[test]
fn semantic_axes_require_a_common_gol_target_even_without_a_join() -> Result<()>
{
    let plan = parse_definition(&json!({
        "version":1,"title":"Aligned readings",
        "sources":[
            {"id":"left","label":"A","grain":"sample","input":{"kind":"history","ids":["x"],"start_ms":1,"end_ms":4,"fields":["entity"]}},
            {"id":"right","label":"B","grain":"sample","input":{"kind":"history","ids":["y"],"start_ms":1,"end_ms":4,"fields":["site"]}}
        ],
        "fields":[
            {"id":"entity","source":"left","kind":"relation","label":"Sample site","semantic":"origin"},
            {"id":"site","source":"right","kind":"relation","label":"Site","semantic":"origin"}
        ],
        "measures":[{"id":"n","source":"left","label":"Samples","field":"entity","op":"count"}],
        "widgets":[{"id":"table","title":"By site","kind":"pivot","rows":["site"],"columns":[],"measures":["n"]}]
    }))?;
    let bind = |ty: &str| {
        plan.check_bindings(
            &[
                (
                    "left".into(),
                    json!({"types":{"entity":"Option<Ref<sample::Site>>"}}),
                ),
                ("right".into(), json!({"types":{"site":ty}})),
            ]
            .into(),
        )
    };
    bind("Ref<sample::Site>")?;
    assert!(bind("Ref<sample::Other>").is_err());
    Ok(())
}

#[test]
fn live_selectors_require_all_coordinates_and_safe_integer_times() -> Result<()>
{
    let check = |input: Value| -> Result<()> {
        let mut dashboard = example();
        *dashboard
            .pointer_mut("/sources/0/input")
            .ok_or_else(|| anyhow::anyhow!("source"))? = input;
        validate_definition(&dashboard)
    };
    let fields = json!(["region", "reading"]);
    let installation = json!({"capability_id":"c","version":"1","workspace_id":"w","revision":"r"});
    let valid = [
        json!({"kind":"instances","fields":fields,"ids":["x"],"installation":installation}),
        json!({"kind":"pipeline","fields":fields,"pipeline":"p","run":"r","step":"s"}),
        json!({"kind":"causal","fields":fields,"ids":["x"]}),
        json!({"kind":"history","fields":fields,"ids":["x"],"start_ms":-10,"end_ms":0}),
    ];
    for input in valid {
        check(input.clone())?;
        let selectors = input
            .as_object()
            .ok_or_else(|| anyhow::anyhow!("selector"))?;
        for key in selectors.keys() {
            let mut missing = selectors.clone();
            missing.remove(key);
            assert!(check(Value::Object(missing)).is_err(), "{key}");
        }
        let mut pinned = selectors.clone();
        pinned.insert("symbol".into(), json!("m::S"));
        pinned.insert("revision".into(), json!("rev"));
        check(Value::Object(pinned.clone()))?;
        pinned.insert("tenant".into(), json!("foreign"));
        assert!(check(Value::Object(pinned)).is_err());
    }
    for ids in [vec![], vec!["x", "x"], vec!["x"; 65]] {
        assert!(
            check(json!({"kind":"causal","fields":fields,"ids":ids})).is_err()
        );
    }
    for time in [-9_007_199_254_740_992_i64, 1, 2] {
        assert!(check(json!({"kind":"events","fields":fields,"ids":["x"],"start_ms":time,"end_ms":1})).is_err());
    }
    Ok(())
}

#[test]
fn report_tables_bind_one_declared_grain() -> Result<()> {
    for (kind, column, valid) in [
        ("pipeline", "@table.steps.events", true),
        ("pipeline", "@observed_ms", true),
        ("events", "@table.steps.events", false),
        ("pipeline", "@table.other.events", false),
        ("pipeline", "@finding.value", false),
        ("pipeline", "@table.steps.x.y", false),
        ("pipeline", "@table.steps.3", false),
        ("pipeline", "@table.steps", false),
    ] {
        let mut candidate = example();
        *candidate
            .pointer_mut("/sources/0/input")
            .ok_or_else(|| anyhow::anyhow!("source"))? = json!({
            "kind":kind,"fields":["region=@table.steps.activity",format!("reading={column}")]
        });
        assert_eq!(validate_template(&candidate).is_ok(), valid, "{column}");
    }
    Ok(())
}

#[test]
fn one_selected_node_per_source() -> Result<()> {
    let a = "a".repeat(32);
    for (b, valid) in [
        (a.clone(), true),
        ("b".repeat(32), false),
        ("x".repeat(32), false),
    ] {
        let mut candidate = example();
        *candidate
            .pointer_mut("/sources/0/input")
            .ok_or_else(|| anyhow::anyhow!("source"))? = json!({
           "kind":"pipeline","fields":[format!("region=@table.{a}.steps.activity"),format!("reading=@table.{b}.steps.events")]
        });
        assert_eq!(validate_template(&candidate).is_ok(), valid);
    }
    Ok(())
}

#[test]
fn study_selector_keeps_one_grain_and_an_optional_exact_pin() -> Result<()> {
    for (column, run, ids, valid) in [
        ("@study.value", json!("a".repeat(64)), json!(["e"]), true),
        ("@study.value", json!("A".repeat(64)), json!(["e"]), false),
        (
            "@study.value",
            json!("a".repeat(64)),
            json!(["e", "f"]),
            false,
        ),
        (
            "@estimate.p_value",
            json!("a".repeat(64)),
            json!(["e"]),
            false,
        ),
        ("@study.raw", json!("a".repeat(64)), json!(["e"]), false),
    ] {
        let mut dashboard = example();
        *dashboard
            .pointer_mut("/sources/0/input")
            .ok_or_else(|| anyhow::anyhow!("source"))? = json!({"kind":"causal","ids":ids,"run":run,"fields":["region=@study.graph",format!("reading={column}")]});
        assert_eq!(validate_definition(&dashboard).is_ok(), valid);
    }
    Ok(())
}

#[test]
fn evaluated_measures_cannot_be_relabelled() -> Result<()> {
    for role in ["evaluated", "observed", "causal", "simulated"] {
        let mut dashboard = example();
        dashboard
            .pointer_mut("/measures/0")
            .and_then(Value::as_object_mut)
            .ok_or_else(|| anyhow::anyhow!("measure"))?
            .insert("role".into(), json!(role));
        if role == "evaluated" {
            assert!(validate_definition(&dashboard).is_err());
        }
        *dashboard
            .pointer_mut("/sources/0/input")
            .ok_or_else(|| anyhow::anyhow!("projection"))? = json!({
            "kind":"pipeline","pipeline":"p","step":"simulate","run":"b".repeat(64),
            "fields":["region=@table.decision_metrics.node","reading=@table.decision_metrics.forecast"]
        });
        assert_eq!(
            validate_definition(&dashboard).is_ok(),
            role == "evaluated"
        );
    }
    Ok(())
}

#[test]
fn simulated_outputs_cannot_be_labeled_observed() -> Result<()> {
    for (role, valid) in
        [("simulated", true), ("observed", false), ("causal", false)]
    {
        let mut dashboard = example();
        dashboard
            .pointer_mut("/measures/0")
            .and_then(Value::as_object_mut)
            .ok_or_else(|| anyhow::anyhow!("measure"))?
            .insert("role".into(), json!(role));
        if role == "simulated" {
            assert!(validate_definition(&dashboard).is_err());
        }
        *dashboard
            .pointer_mut("/sources/0/input")
            .ok_or_else(|| anyhow::anyhow!("projection"))? = json!({
            "kind":"pipeline","pipeline":"p","step":"simulate","run":"b".repeat(64),
            "fields":["region=@table.scenario_outcomes.node","reading=@table.scenario_outcomes.mean"]
        });
        assert_eq!(validate_definition(&dashboard).is_ok(), valid);
    }
    Ok(())
}
