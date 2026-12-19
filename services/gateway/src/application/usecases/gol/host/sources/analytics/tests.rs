use anyhow::Result;
use serde_json::json;

use super::*;

#[test]
fn selectors_are_closed_and_never_admit_authority_or_queries() -> Result<()> {
    let source = json!({"kind":"events","ids":["event"],"start_ms":0,"end_ms":8,"fields":["x=a"],"symbol":"m::T","revision":"r"});
    Selection::parse(&source)?;
    for key in [
        "tenant",
        "user",
        "sql",
        "admission",
        "url",
        "token",
        "context",
        "path",
    ] {
        let mut candidate = source.clone();
        candidate
            .as_object_mut()
            .context("Object")?
            .insert(key.into(), json!("x"));
        assert!(Selection::parse(&candidate).is_err());
    }
    for fields in [
        json!([]),
        json!(["x=a", "x=b"]),
        json!(["__proto__=x"]),
        json!(["x=y=z"]),
        json!(["x="]),
        json!(["x=https://external.invalid"]),
    ] {
        let mut candidate = source.clone();
        candidate
            .as_object_mut()
            .context("Object")?
            .insert("fields".into(), fields);
        assert!(Selection::parse(&candidate).is_err());
    }
    Ok(())
}

#[test]
fn mixed_or_stale_pins_fail_the_entire_projection() -> Result<()> {
    let pin = Pin {
        symbol: "m::T".into(),
        revision: "r".into(),
        generation: "g".into(),
    };
    let requested = Selection::parse(
        &json!({"kind":"causal","ids":["a"],"fields":["observation_count"],"symbol":"m::T","revision":"r"}),
    )?;
    requested.check(&pin)?;
    for field in 0..3 {
        let mut changed = pin.clone();
        match field {
            0 => changed.symbol.push('x'),
            1 => changed.revision.push('x'),
            _ => changed.generation.push('x'),
        }
        let mut rows = Projection::default();
        rows.bind(pin.clone())?;
        assert!(rows.bind(changed.clone()).is_err());
        if field < 2 {
            assert!(requested.check(&changed).is_err());
        }
    }
    Ok(())
}

#[test]
fn causal_grains_preserve_nulls_and_never_expose_unselected_data() -> Result<()>
{
    let summary = json!({"observation_count":2,"root_estimates":[{"p_value":null},{"p_value":0.2}],"private":123});
    assert_eq!(
        estimates(&summary, &["n=observation_count".into()])?,
        vec![json!({"n":2})]
    );
    assert_eq!(
        estimates(&summary, &["p=@estimate.p_value".into()])?,
        vec![json!({"p":null}), json!({"p":0.2})]
    );
    assert!(estimates(&summary, &["private".into()]).is_err());
    assert!(
        estimates(
            &summary,
            &["p=@estimate.p_value".into(), "n=observation_count".into()]
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn projection_limits_apply_across_all_ids_and_preserve_alignment() -> Result<()>
{
    let mut output = Projection::default();
    for index in 0..512 {
        let id = index.to_string();
        output.push(&id, json!({"n":index}))?;
        assert_eq!(output.ids.last(), Some(&id));
        assert_eq!(output.rows.last(), Some(&json!({"n":id})));
    }
    assert!(output.push("overflow", json!({"n":0})).is_err());
    for cell in [json!({}), json!([]), json!("a".repeat(4097))] {
        assert!(Projection::default().push("id", json!({"n":cell})).is_err());
    }
    Ok(())
}

#[test]
fn normalized_numbers_preserve_integer_precision_and_scalar_types()
-> Result<()> {
    let mut row = json!({
        "large":9_007_199_254_740_993_u64,
        "negative":i64::MIN, "decimal":-0.125, "flag":false, "missing":null
    });
    normalize(&mut row)?;
    assert_eq!(
        row,
        json!({
            "large":"9007199254740993",
            "negative":"-9223372036854775808", "decimal":"-0.125", "flag":false, "missing":null
        })
    );
    Ok(())
}

#[test]
fn ordinal_replay_requires_the_entire_approved_dataset_and_unique_indices()
-> Result<()> {
    let source = vec![json!({"v":0.5}), json!({"v":2.5})];
    let digest = "a".repeat(64);
    let response = json!({"snapshot":digest,"rows":[{"v":"0.5"},{"v":"2.5"}]});
    let fields = vec!["reading=v".to_owned()];
    assert_eq!(
        select_rows(&response, &source, &digest, &[1, 0], &fields)?,
        vec![json!({"reading":2.5}), json!({"reading":0.5})]
    );
    for indices in [vec![], vec![0, 0], vec![2], vec![usize::MAX]] {
        assert!(
            select_rows(&response, &source, &digest, &indices, &fields)
                .is_err()
        );
    }
    assert!(
        select_rows(&response, &source, &"b".repeat(64), &[1], &fields)
            .is_err()
    );
    let changed = vec![json!({"v":0.1}), json!({"v":2.5})];
    assert!(select_rows(&response, &changed, &digest, &[1], &fields).is_err());
    assert!(
        select_rows(&response, &source, &digest, &[1], &["r=private".into()])
            .is_err()
    );
    Ok(())
}

#[test]
fn same_rows_do_not_replay_across_tenants_or_replaced_observations()
-> Result<()> {
    let request = json!({"kind":"events","ids":["event"],"start_ms":0,"end_ms":8,"fields":["v"]});
    let source = Selection::parse(&request)?;
    let snapshot = |tenant: &str, observation: &str| -> Result<Value> {
        let mut projection = Projection::default();
        projection.bind(Pin {
            symbol: "m::T".into(),
            generation: "g".into(),
            revision: "r".into(),
        })?;
        projection.evidence.push(json!(observation));
        projection.types.insert("v".into(), "U64".into());
        projection.push("event", json!({"v":u64::MAX}))?;
        projection.finish(&source, tenant, &request)
    };
    let first = snapshot("t", "proof_a")?;
    assert_eq!(
        first.pointer("/rows/0/v"),
        Some(&json!("18446744073709551615"))
    );
    assert!(!first.to_string().contains("proof_a"));
    assert_eq!(first, snapshot("t", "proof_a")?);
    assert_ne!(
        first.get("snapshot"),
        snapshot("other", "proof_a")?.get("snapshot")
    );
    assert_ne!(
        first.get("snapshot"),
        snapshot("t", "proof_b")?.get("snapshot")
    );
    Ok(())
}

#[test]
fn joins_preserve_the_exact_authorized_reference_target_and_nullability()
-> Result<()> {
    use crate::application::usecases::gol::GolProperty;
    let schema = GolSymbol {
        key: "a::Sample".into(),
        name: "Sample".into(),
        kind: "entity".into(),
        references: Vec::new(),
        properties: vec![GolProperty {
            key: "a::Sample.parents".into(),
            name: "parents".into(),
            type_name: "Option<List<Ref<a::Parent>>>".into(),
        }],
    };
    let mut output = Projection::default();
    output.schema(&schema, &["id=@id".into(), "p=parents".into()], true)?;
    assert_eq!(
        output.types.get("id").map(String::as_str),
        Some("Ref<a::Sample>")
    );
    assert_eq!(
        output.types.get("p").map(String::as_str),
        Some("Option<List<Ref<a::Parent>>>")
    );
    output.push("a", json!({"id":"a","p":["b","c"]}))?;
    output.push("b", json!({"id":"b","p":null}))?;
    assert!(output.push("c", json!({"id":["x"],"p":null})).is_err());
    assert!(output.schema(&schema, &["hidden".into()], true).is_err());
    Ok(())
}

#[test]
fn analytical_tables_keep_integer_time_and_decimal_measure_types() -> Result<()>
{
    let mut projection = Projection::default();
    let fields = [
        "at=@table.m.at",
        "count=@table.m.count",
        "cost=@table.m.cost",
        "step=@step",
    ]
    .map(str::to_owned);
    projection.derived("run",&fields,json!({"at":9007199254740993_i64,"count":23,"cost":2.5,"step":"measure"}),false)?;
    assert_eq!(projection.types.get("at").context("time")?, "I64");
    assert_eq!(projection.types.get("count").context("count")?, "I64");
    assert_eq!(projection.types.get("cost").context("cost")?, "F64");
    assert_eq!(
        projection.rows.first().context("missing row")?.get("at"),
        Some(&json!("9007199254740993"))
    );
    Ok(())
}

#[test]
fn study_pins_require_a_single_entity_and_a_canonical_run() -> Result<()> {
    let source = |ids: Value, run: Value| json!({"kind":"causal","ids":ids,"run":run,"fields":["v=@study.value"]});
    let digest = "a".repeat(64);
    Selection::parse(&source(json!(["a"]), json!(digest)))?;
    assert!(
        Selection::parse(&source(json!(["a", "b"]), json!(digest))).is_err()
    );
    for invalid in [
        json!(""),
        json!("a".repeat(63)),
        json!("A".repeat(64)),
        json!(null),
    ] {
        assert!(Selection::parse(&source(json!(["a"]), invalid)).is_err());
    }
    Ok(())
}

#[test]
fn study_projections_preserve_abstention_and_reject_invalid_evidence()
-> Result<()> {
    let record = json!({"kind":"effect","graph":"g","method":"m","source":"x","target":"y","detail":"latent","status":"abstained","scale":1,"lag":0,"samples":10,"value":null,"private":true});
    let signed = |version: u8, records: Vec<Value>| json!({"investigation":json!({"version":version,"records":records,"private":"secret"}).to_string()});
    let value = signed(1, vec![record.clone()]);
    let fields = [
        "n=@study.samples".into(),
        "value=@study.value".into(),
        "run=@study.run".into(),
        "status=@study.status".into(),
    ];
    assert!(study::hypothesis(&value, "g").is_err());
    let mut hypothesis = record.clone();
    let properties = hypothesis.as_object_mut().context("record")?;
    properties.insert("kind".into(), json!("hypothesis"));
    properties.insert("status".into(), json!("assumed"));
    let active = signed(1, vec![hypothesis.clone()]);
    study::hypothesis(&active, "g")?;
    assert!(study::hypothesis(&active, "other").is_err());
    hypothesis
        .as_object_mut()
        .context("record")?
        .insert("status".into(), json!("invalidated"));
    assert!(study::hypothesis(&signed(1, vec![hypothesis]), "g").is_err());
    let rows = study::rows(&value, "key", &fields)?;
    let mut projection = Projection::default();
    for row in rows {
        projection.derived("entity", &fields, row, true)?;
    }
    assert_eq!(
        projection.rows,
        vec![json!({"n":"10","value":null,"run":"key","status":"abstained"})]
    );
    assert_eq!(
        projection.types.get("value").map(String::as_str),
        Some("Option<F64>")
    );
    assert_eq!(projection.types.get("n").map(String::as_str), Some("U64"));
    for column in
        ["a=@study.private", "a=@estimate.p_value", "a=investigation"]
    {
        assert!(study::rows(&value, "key", &[column.into()]).is_err());
    }
    for bad in [
        signed(2, vec![record.clone()]),
        signed(1, vec![record.clone(); 513]),
        signed(1, vec![json!({})]),
        json!({}),
    ] {
        assert!(study::rows(&bad, "key", &fields).is_err());
    }
    for (key, bad) in [
        ("samples", json!(-1)),
        ("probability", json!(1.1)),
        ("scale", json!(0)),
    ] {
        let mut row = record.clone();
        row.as_object_mut()
            .context("record")?
            .insert(key.into(), bad);
        assert!(study::rows(&signed(1, vec![row]), "key", &fields).is_err());
    }
    Ok(())
}
