//! Validate selectors and the live relation keys admitted by Gateway.

use super::{
    BTreeMap, BTreeSet, Cardinality, Context, Definition, Field, Kind, Result,
    Source, Value, distinct, ensure, name, plain,
};

fn selector(value: &Value) -> Result<&str> {
    value
        .as_str()
        .filter(|s| s.len() <= 512 && plain(s, 512))
        .context("Invalid source selector")
}

fn ids(value: &Value) -> Result<()> {
    let list = value.as_array().context("Missing identities")?;
    let mut seen = BTreeSet::new();
    ensure!((1..=64).contains(&list.len()), "Invalid source size");
    for id in list {
        ensure!(seen.insert(selector(id)?), "Duplicate identity");
    }
    Ok(())
}

fn result_name(value: &str) -> bool {
    (1..=128).contains(&value.len()) &&
        value.bytes().enumerate().all(|(index, ch)| {
            ch.is_ascii_alphabetic() ||
                ch == b'_' ||
                (index > 0 && ch.is_ascii_digit())
        })
}

fn check_table(kind: &str, fields: &[Value]) -> Result<()> {
    if !fields
        .iter()
        .any(|field| field.as_str().is_some_and(|s| s.contains("=@table.")))
    {
        return Ok(());
    }
    ensure!(kind == "pipeline", "Result tables require a pipeline");
    let mut names = BTreeSet::new();
    for field in fields {
        let (_, column) = selector(field)?
            .split_once('=')
            .context("Expected table alias")?;
        if matches!(column, "@observed_ms" | "@step" | "@id") {
            continue;
        }
        let (table, key) = column
            .strip_prefix("@table.")
            .and_then(|path| path.rsplit_once('.'))
            .context("Mixed result grains")?;
        ensure!(
            table.split_once('.').map_or_else(
                || result_name(table),
                |(node, name)| node.len() == 32 &&
                    node.bytes()
                        .all(|b| b.is_ascii_digit() ||
                            (b'a'..=b'f').contains(&b)) &&
                    !name.starts_with("scenario_") &&
                    !name.starts_with("decision_") &&
                    result_name(name)
            ) && result_name(key),
            "Invalid table column"
        );
        names.insert(table);
    }
    ensure!(names.len() == 1, "Mixed result tables");
    Ok(())
}

/// Enforce one record grain and a single canonical entity pin for historical
/// studies. Both persisted definitions and live selectors use this contract.
///
/// # Errors
/// Returns an error for mixed grains, unknown columns or ambiguous run pins.
pub fn validate_study(value: &Value) -> Result<()> {
    let fields = value
        .get("fields")
        .and_then(Value::as_array)
        .context("Missing fields")?;
    let run = value.get("run");
    if run.is_none() &&
        !fields
            .iter()
            .any(|f| f.as_str().is_some_and(|s| s.contains("=@study.")))
    {
        return Ok(());
    }
    let mut study = false;
    for field in fields {
        let (_, column) = selector(field)?
            .split_once('=')
            .context("Expected study alias")?;
        if column == "@id" {
            continue;
        }
        ensure!(
            matches!(
                column.strip_prefix("@study."),
                Some(
                    "run" |
                        "graph" |
                        "kind" |
                        "source" |
                        "target" |
                        "method" |
                        "status" |
                        "detail" |
                        "scale" |
                        "lag" |
                        "samples" |
                        "value" |
                        "lower" |
                        "upper" |
                        "probability"
                )
            ),
            "Invalid study column"
        );
        study = true;
    }
    ensure!(study, "Missing study field");
    if let Some(pin) = run {
        let key = selector(pin)?;
        ensure!(
            key.len() == 64 &&
                key.bytes().all(
                    |b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
                ) &&
                value
                    .get("ids")
                    .and_then(Value::as_array)
                    .is_some_and(|ids| ids.len() == 1),
            "Invalid study pin"
        );
    }
    Ok(())
}

fn check_input(value: &Value, template: bool) -> Result<&[Value]> {
    let input = value.as_object().context("Expected source")?;
    let get = |key: &str| input.get(key).context("Missing selector");
    let kind = selector(get("kind")?)?;
    let settings: &[&str] = match kind {
        "causal" => {
            validate_study(value)?;
            &["ids"]
        },
        "pipeline" => &["pipeline", "run", "step"],
        "instances" => &["ids", "installation"],
        "events" | "history" => &["ids", "start_ms", "end_ms"],
        _ => anyhow::bail!("Unknown selector"),
    };
    let fields = get("fields")?.as_array().context("Missing columns")?;
    ensure!((1..=32).contains(&fields.len()), "Invalid projection width");
    check_table(kind, fields)?;
    if template {
        ensure!(input.len() == 2, "Template selector");
        return Ok(fields);
    }
    for key in input.keys() {
        match key.as_str() {
            "kind" | "fields" => {},
            "run" if kind == "causal" => {},
            "symbol" | "revision" => {
                selector(get(key)?)?;
            },
            other => ensure!(settings.contains(&other), "Unexpected selector"),
        }
    }
    for key in settings {
        let v = get(key)?;
        match *key {
            "ids" => ids(v)?,
            "installation" => {
                let install = v.as_object().context("Missing installation")?;
                ensure!(install.len() == 4, "Invalid installation");
                for part in
                    ["workspace_id", "version", "capability_id", "revision"]
                {
                    selector(
                        install
                            .get(part)
                            .context("Missing installation parameter")?,
                    )?;
                }
            },
            "start_ms" | "end_ms" => {
                let time = v.as_i64().context("Invalid time")?;
                ensure!(
                    time.unsigned_abs() <= 9_007_199_254_740_991,
                    "Unsafe timestamp"
                );
            },
            _ => {
                selector(v)?;
            },
        }
    }
    if matches!(kind, "events" | "history") {
        ensure!(
            get("start_ms")?.as_i64() < get("end_ms")?.as_i64(),
            "Empty time window"
        );
    }
    Ok(fields)
}

impl Source {
    pub(super) fn check(
        &self,
        plan: &Definition,
        template: bool,
    ) -> Result<()> {
        ensure!(
            plain(&self.label, 120) && name(&self.grain),
            "Invalid source grain"
        );
        let fields = check_input(&self.input, template)?;
        let projects = |prefix: &str| {
            fields.iter().any(|field| {
                field.as_str().is_some_and(|s| s.contains(prefix))
            })
        };
        let simulated = projects("=@table.scenario_");
        let evaluated = projects("=@table.decision_");
        for measure in plan.measures.iter().filter(|m| m.source == self.id) {
            ensure!(
                measure.role.is_none() ||
                    (matches!(measure.role, Some(super::Role::Simulated)) ==
                        simulated &&
                        matches!(
                            measure.role,
                            Some(super::Role::Evaluated)
                        ) == evaluated),
                "Incompatible evidence role"
            );
        }
        let mut aliases = BTreeSet::new();
        for field in fields {
            let item = selector(field)?;
            let (alias, key) = item.split_once('=').unwrap_or((item, item));
            let key = key.strip_prefix('@').unwrap_or(key);
            ensure!(
                !key.is_empty() &&
                    key.bytes().all(|b| b.is_ascii_alphanumeric() ||
                        matches!(b, b'_' | b'.')) &&
                    aliases.insert(alias) &&
                    plan.field(alias)?.source == self.id,
                "Invalid projection binding"
            );
        }
        let declared = plan.fields.iter().filter(|f| f.source == self.id);
        ensure!(
            declared.clone().count() == aliases.len() &&
                distinct(declared.filter_map(|f| f.semantic.as_ref())),
            "Incomplete or ambiguous projection"
        );
        Ok(())
    }
}

fn parameter<'a>(ty: &'a str, prefix: &str) -> Option<&'a str> {
    ty.strip_prefix(prefix)?.strip_suffix('>')
}

impl Field {
    fn accepts(&self, ty: &str) -> bool {
        let ty = parameter(ty, "Option<").unwrap_or(ty);
        let integer = matches!(
            ty,
            "I8" | "I16" |
                "I32" |
                "I64" |
                "I128" |
                "U8" |
                "U16" |
                "U32" |
                "U64" |
                "U128"
        );
        match self.kind {
            Kind::Boolean => ty == "Bool",
            Kind::Decimal => integer || matches!(ty, "F32" | "F64"),
            Kind::Integer | Kind::Timestamp => integer,
            Kind::Text => {
                matches!(ty, "String" | "Char") ||
                    (!ty.contains('<') && ty.contains("::"))
            },
            Kind::Relation => {
                let item = parameter(ty, "List<");
                item.is_some() == self.many &&
                    parameter(item.unwrap_or(ty), "Ref<").is_some()
            },
        }
    }

    fn unique_keys(&self, sources: &BTreeMap<String, Value>) -> Result<()> {
        let rows = sources
            .get(&self.source)
            .and_then(|s| s.get("rows"))
            .and_then(Value::as_array)
            .context("Missing target")?;
        let mut seen = BTreeSet::new();
        for row in rows {
            let key = row.get(&self.id).context("Missing relation key")?;
            if !key.is_null() {
                ensure!(
                    seen.insert(key.to_string()),
                    "Non-unique relation key"
                );
            }
        }
        Ok(())
    }
}

impl Definition {
    /// Check live type bindings and functional dependencies before any join.
    ///
    /// # Errors
    /// Returns an error on type drift, missing projections or duplicate keys.
    pub fn check_bindings(
        &self,
        sources: &BTreeMap<String, Value>,
    ) -> Result<()> {
        let mut references = BTreeMap::new();
        let mut axes = BTreeMap::new();
        for field in &self.fields {
            let ty = sources
                .get(&field.source)
                .and_then(|s| s.get("types"))
                .and_then(|types| types.get(&field.id))
                .and_then(Value::as_str)
                .context("Missing bound type")?;
            ensure!(field.accepts(ty), "Incompatible analytical type");
            let ty = parameter(ty, "Option<").unwrap_or(ty);
            if let Some(target) =
                parameter(parameter(ty, "List<").unwrap_or(ty), "Ref<")
            {
                if let Some(axis) = &field.semantic &&
                    let Some(previous) = axes.insert(axis, target)
                {
                    ensure!(
                        previous == target,
                        "Incompatible semantic targets"
                    );
                }
                references.insert(&field.id, target);
            }
        }
        for relation in &self.relations {
            if let (Some(left), Some(right)) =
                (references.get(&relation.from), references.get(&relation.to))
            {
                ensure!(left == right, "Incompatible GOL reference targets");
            }
            if relation.cardinality != Cardinality::ManyToMany {
                self.field(&relation.to)?.unique_keys(sources)?;
            }
            if relation.cardinality == Cardinality::OneToOne {
                self.field(&relation.from)?.unique_keys(sources)?;
            }
        }
        Ok(())
    }
}
