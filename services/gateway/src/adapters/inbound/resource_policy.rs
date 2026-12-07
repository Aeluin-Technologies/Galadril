//! Versioned resource selection from the registered catalog.

use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Binding<'a> {
    version: u8,
    resource: &'a str,
    #[serde(borrow)]
    operation: Operation<'a>,
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum Operation<'a> {
    Select { parameter: &'a str },
}

fn selection_parameter<'catalog>(
    source: &Value,
    resource: &str,
    resolve: &impl Fn(&str, Option<&str>) -> Option<&'catalog Value>,
) -> Option<&'catalog str> {
    let id = source.get("capability_id")?.as_str()?;
    let version = source.get("capability_version")?.as_str()?;
    let schema = resolve(id, Some(version))?;
    let binding =
        Binding::deserialize(schema.get("x-galadril-resource-binding")?)
            .ok()?;
    if binding.version != 1 || binding.resource != resource {
        return None;
    }
    let Operation::Select { parameter } = binding.operation;
    Some(parameter)
}

/// Matches a collected resource against the exact published input binding.
pub(super) fn selects<'catalog>(
    definition: &Value,
    resource: &str,
    selected: &str,
    resolve: impl Fn(&str, Option<&str>) -> Option<&'catalog Value>,
) -> bool {
    definition
        .get("sources")
        .and_then(Value::as_array)
        .is_some_and(|sources| {
            sources.iter().any(|source| {
                selection_parameter(source, resource, &resolve).is_some_and(
                    |parameter| {
                        source.get(parameter).and_then(Value::as_str) ==
                            Some(selected)
                    },
                )
            })
        })
}
