use anyhow::Result;
use serde_json::json;

use super::{Plan, Snapshot};

fn fixture() -> Result<(Plan, Snapshot)> {
    let plan = Plan::parse(
        r#"{"version":1,"title":"Readings","sources":[{"id":"obs","label":"Events","grain":"observation","input":{"kind":"events","ids":["event"],"start_ms":0,"end_ms":1000,"fields":["region","reading"]}}],"fields":[{"id":"region","label":"Region","source":"obs","kind":"text"},{"id":"reading","label":"Reading","source":"obs","kind":"decimal","unit":"m"}],"measures":[{"id":"avg","source":"obs","label":"Mean","field":"reading","op":"mean","unit":"m"}],"widgets":[{"id":"pivot","title":"By region","kind":"pivot","rows":["region"],"columns":[],"measures":["avg"]}]}"#,
    )?;
    let source = json!({"snapshot":"a".repeat(64),"symbol":"demo::Observation","revision":"current","generation":"g","rows":[{"reading":"1","region":"north"}],"ids":["event"],"types":{"reading":"F64","region":"String"}});
    let snapshot = plan.bind([("obs".to_owned(), source)].into())?;
    Ok((plan, snapshot))
}

#[test]
fn scope_is_a_selection_and_never_a_capability() -> Result<()> {
    let (plan, snapshot) = fixture()?;
    let selection =
        r#"[{"source":"obs","indices":[0],"fields":["value=reading"]}]"#;
    let output = snapshot.scope(&plan, &snapshot.key, selection)?;
    assert_eq!(
        output.pointer("/inputs/0/fields/0"),
        Some(&json!("value=reading"))
    );
    assert!(!output.to_string().contains("north"));
    assert!(snapshot.scope(&plan, "different", selection).is_err());
    for invalid in [
        r#"[{"source":"obs","indices":[]}]"#,
        r#"[{"source":"obs","indices":[0,0]}]"#,
        r#"[{"source":"obs","indices":[1]}]"#,
        r#"[{"source":"obs","indices":[0],"fields":["x=hidden"]}]"#,
        r#"[{"source":"obs","indices":[0],"fields":["x=region","x=reading"]}]"#,
        r#"[{"source":"obs","indices":[0],"tenant_id":"foreign"}]"#,
    ] {
        assert!(snapshot.scope(&plan, &snapshot.key, invalid).is_err());
    }
    Ok(())
}

#[test]
fn delta_suppresses_bytes_only_after_live_admission() -> Result<()> {
    let (_, snapshot) = fixture()?;
    let prior = json!({"obs":"a".repeat(64)}).to_string();
    assert_eq!(
        snapshot.delta(Some(&prior))?.get("sources"),
        Some(&json!({}))
    );
    let (plan, snapshot) = fixture()?;
    assert!(snapshot.delta(None)?.pointer("/sources/obs/rows").is_some());
    let (_, mut snapshot) = fixture()?;
    snapshot.sources.clear();
    assert!(plan.bind(snapshot.sources).is_err());
    Ok(())
}

#[test]
fn tenant_concurrency_is_bounded_and_released_on_drop() -> Result<()> {
    let mut admitted = (0..4)
        .map(|_| super::permit("busy"))
        .collect::<Result<Vec<_>>>()?;
    assert!(super::permit("busy").is_err());
    let _independent = super::permit("second")?;
    admitted.clear();
    let _replacement = super::permit("busy")?;
    Ok(())
}
