//! Exercise manifest resolution with deterministic admitted evidence.

use anyhow::{Result, ensure};
use serde_json::{Value, json};

use super::{Evidence, ModelInput, RawOrigin, Resolution, StoredSource};

struct Admitted {
    control: Value,
    report: Value,
    original: Value,
}

impl Evidence for Admitted {
    async fn raw(
        &self,
        key: &str,
        pin: Option<&str>,
        digest: Option<&str>,
        limit: usize,
    ) -> Result<Value> {
        let value = match (key, pin, digest) {
            ("manifest", Some("rev"), None) => self.control.clone(),
            ("base", Some("original"), None) => self.original.clone(),
            ("data", None, None) => json!({"x":1}),
            ("org/raw/group/events.json", None, Some(sha))
                if sha == "c".repeat(64) =>
            {
                json!([{"unit":"u1","context":"cold","node":"b".repeat(32),"arm":"chosen","at_ms":2000,"value":1,"propensity":null}])
            },
            _ => anyhow::bail!("Unexpected read"),
        };
        ensure!(serde_json::to_vec(&value)?.len() <= limit, "Quota");
        Ok(value)
    }

    async fn analytical(
        &self,
        _input: &ModelInput,
        _isolated: bool,
    ) -> Result<Vec<Value>> {
        anyhow::bail!("Unexpected analysis")
    }

    async fn stored(
        &self,
        _source: &StoredSource,
        _isolated: bool,
    ) -> Result<Vec<Value>> {
        anyhow::bail!("Unexpected stored input")
    }

    async fn study(&self, _link: &mut Value) -> Result<()> {
        anyhow::bail!("Unexpected study")
    }

    async fn report(
        &self,
        run: &str,
        digest: &str,
    ) -> Result<(Value, RawOrigin)> {
        ensure!(
            run == "a".repeat(64) && digest == "b".repeat(64),
            "Unpinned report"
        );
        Ok((
            self.report.clone(),
            RawOrigin {
                object: "raw:base".into(),
                revision: "original".into(),
            },
        ))
    }
}

fn manifest(inputs: &Value) -> Value {
    json!({"galadril_partition":{"pipeline":"p","revision":"r","step":"s",
    "request_id":"4f9a2c01-c30b-4be2-a9ef-89c27eae368c","inputs":inputs}})
}

fn replay() -> Value {
    json!([{"kind":"replay","run_id":"a".repeat(64),"data_digest":"b".repeat(64)}])
}

impl Admitted {
    async fn resolve(
        &self,
        own: bool,
        scenario: Option<&Value>,
    ) -> Result<Value> {
        Resolution {
            evidence: self,
            pipeline: "p",
            revision: "r",
            owner: "s",
            own,
        }
        .resolve_manifest("manifest", "rev", false, scenario)
        .await
    }
}

#[tokio::test]
async fn replay_reauthorizes_the_pinned_base_before_projecting_rows()
-> Result<()> {
    let mut evidence = Admitted {
        control: manifest(&replay()),
        report: json!({"run_id":"a".repeat(64),"data_digest":"b".repeat(64)}),
        original: manifest(&json!([{"kind":"raw","key":"data"}])),
    };
    let direct = evidence.resolve(true, None).await?;
    assert_eq!(direct.get("prior"), Some(&evidence.report));
    assert_eq!(direct.get("rows"), Some(&json!([{"x":1}])));
    let inherited = evidence.resolve(false, None).await?;
    assert_eq!(inherited.get("prior"), Some(&Value::Null));
    assert!(evidence.resolve(true, Some(&json!({}))).await.is_err());
    evidence.original = manifest(&replay());
    assert!(evidence.resolve(true, None).await.is_err());
    let key = json!({"kind":"raw","key":"data"});
    evidence.original = manifest(&json!([key, key]));
    assert!(evidence.resolve(true, None).await.is_err());
    evidence.control = json!([{"x":2}]);
    assert!(evidence.resolve(true, None).await.is_err());
    assert_eq!(
        evidence.resolve(false, None).await?.get("rows"),
        Some(&evidence.control)
    );
    Ok(())
}

#[tokio::test]
async fn observations_require_isolated_optimization_and_a_matching_digest()
-> Result<()> {
    let mut control = manifest(&replay());
    let command = control
        .pointer_mut("/galadril_partition")
        .and_then(Value::as_object_mut)
        .ok_or_else(|| anyhow::anyhow!("Missing manifest"))?;
    command.insert("decision".into(),json!({"version":1,"kind":"observe","key":"org/raw/group/events.json","sha256":"c".repeat(64)}));
    let mut evidence = Admitted {
        control,
        original: json!([{"x":2}]),
        report: json!({
            "run_id":"a".repeat(64),"data_digest":"b".repeat(64),
            "scenario":{"version":1,"reference":"d".repeat(64),"optimization":{}},"decision":{}
        }),
    };
    let plan = json!({"optimization":{}});
    assert!(evidence.resolve(false, Some(&plan)).await.is_err());
    assert!(evidence.resolve(true, Some(&json!({}))).await.is_err());
    let response = evidence.resolve(true, Some(&plan)).await?;
    assert!(response.pointer("/decision/key").is_none());
    assert_eq!(
        response.pointer("/decision/rows/0/unit"),
        Some(&json!("u1"))
    );
    let hash = evidence
        .control
        .pointer_mut("/galadril_partition/decision/sha256")
        .ok_or_else(|| anyhow::anyhow!("Missing hash"))?;
    *hash = json!("e".repeat(64));
    assert!(evidence.resolve(true, Some(&plan)).await.is_err());
    Ok(())
}
