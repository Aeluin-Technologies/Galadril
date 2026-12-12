//! Versioned declarative frontend metadata for an operator-approved release.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Number;

pub(crate) const MAX_DESCRIPTOR_BYTES: usize = 64 * 1024;
const MAX_ENTRIES: usize = 64;
const MAX_FIELDS: usize = 32;
const MAX_EXPANDED_DEPTH: usize = 5;

/// The immutable presentation and action manifest linked to a release.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct FrontendDescriptor {
    version: u8,
    entries: Vec<FrontendEntry>,
    #[serde(default)]
    actions: Vec<String>,
    permission: FrontendPermission,
}

/// Host permission checked before disclosing or invoking a frontend release.
#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum FrontendPermission {
    /// View tenant resources.
    View,
    /// Ingest material into the tenant.
    Ingest,
    /// Manage tenant settings.
    Manage,
}

#[derive(Clone, Copy, Eq, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum FrontendKind {
    Page,
    Settings,
    Navigation,
    Widget,
    Modal,
    Resource,
    Action,
    Selector,
    ParameterEditor,
    Form,
    Component,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum FrontendLayout {
    Stack,
    Grid,
    Tabs,
    Accordion,
    Drawer,
    Wizard,
    Table,
    List,
    Cards,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum FrontendIcon {
    Settings,
    Document,
    Data,
    Connection,
    Chart,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct FrontendEntry {
    id: String,
    kind: FrontendKind,
    title: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    route: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    aliases: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    description: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    fields: Vec<FrontendField>,
    #[serde(skip_serializing_if = "Option::is_none")]
    action: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    action_label: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    results: Vec<FrontendResult>,
    #[serde(skip_serializing_if = "Option::is_none")]
    layout: Option<FrontendLayout>,
    #[serde(skip_serializing_if = "Option::is_none")]
    icon: Option<FrontendIcon>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    children: Vec<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    steps: Vec<FrontendStep>,
    #[serde(skip_serializing_if = "Option::is_none")]
    load_action: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    target: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    when: Option<Condition>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct FrontendResult {
    id: String,
    label: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    hidden: Option<bool>,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct FrontendField {
    id: String,
    label: String,
    #[serde(rename = "type")]
    kind: FieldKind,
    #[serde(default)]
    required: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    placeholder: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    options: Vec<FrontendOption>,
    #[serde(skip_serializing_if = "Option::is_none")]
    options_action: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    step: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    group: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    help: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    when: Option<Condition>,
    #[serde(skip_serializing_if = "Option::is_none")]
    min: Option<Number>,
    #[serde(skip_serializing_if = "Option::is_none")]
    max: Option<Number>,
    #[serde(skip_serializing_if = "Option::is_none")]
    default: Option<Scalar>,
    #[serde(skip_serializing_if = "Option::is_none")]
    multiple: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    context: Option<bool>,
}

#[derive(Clone, Copy, Eq, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum FieldKind {
    Text,
    Password,
    Number,
    Boolean,
    Select,
    Resource,
    Email,
    Host,
    Integer,
    Textarea,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct FrontendOption {
    value: String,
    label: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct FrontendStep {
    id: String,
    title: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    description: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    action: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    when: Option<Condition>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Condition {
    field: String,
    equals: Scalar,
}

#[derive(Deserialize, Serialize)]
#[serde(untagged)]
enum Scalar {
    Text(String),
    Flag(bool),
    Number(Number),
}

impl FrontendDescriptor {
    /// Parse and validate a frontend approval document at a trust boundary.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid, executable, or oversized descriptor.
    pub fn parse(json: &str) -> Result<Self> {
        ensure!(
            json.len() <= MAX_DESCRIPTOR_BYTES,
            "Oversized frontend descriptor"
        );
        let descriptor: Self = serde_json::from_str(json)?;
        descriptor.validate()?;
        Ok(descriptor)
    }

    /// Return the permission required for the release's frontend.
    pub const fn permission(&self) -> FrontendPermission {
        self.permission
    }

    /// Check whether this release declares any frontend operations.
    pub fn has_actions(&self) -> bool {
        !self.actions.is_empty()
    }

    /// Match an action against the exact operator-approved allowlist.
    pub fn permits_action(&self, action: &str) -> bool {
        self.actions.iter().any(|entry| entry == action)
    }

    /// Only the host can initiate consent or submit the return code.
    fn permits_presentation_action(&self, action: &str) -> bool {
        !matches!(
            action,
            "consent_begin" | "consent_complete" | "consent_providers"
        ) && self.permits_action(action)
    }

    /// Enumerate the actions referenced by an approved frontend release.
    pub fn actions(&self) -> impl Iterator<Item = &str> {
        self.actions.iter().map(String::as_str)
    }

    /// Enumerate actions that Studio may call automatically in a mounted
    /// panel.
    pub fn read_actions(&self) -> impl Iterator<Item = &str> {
        self.entries.iter().flat_map(|entry| {
            entry
                .load_action
                .iter()
                .chain(
                    entry
                        .fields
                        .iter()
                        .filter_map(|field| field.options_action.as_ref()),
                )
                .map(String::as_str)
        })
    }

    pub(crate) fn into_json(self) -> Result<String> {
        self.validate()?;
        let json = serde_json::to_string(&self)?;
        ensure!(
            json.len() <= MAX_DESCRIPTOR_BYTES,
            "Oversized frontend descriptor"
        );
        Ok(json)
    }

    fn validate(&self) -> Result<()> {
        ensure!(
            self.version == 1 &&
                (1..=MAX_ENTRIES).contains(&self.entries.len()) &&
                self.actions.len() <= MAX_ENTRIES &&
                unique_identifiers(self.actions.iter().map(String::as_str)) &&
                unique_identifiers(
                    self.entries.iter().map(|entry| entry.id.as_str())
                ),
            "Invalid frontend descriptor version, identifiers, or size"
        );
        let mut routes = BTreeSet::new();
        for entry in &self.entries {
            entry.validate(self, &mut routes)?;
        }
        self.validate_entry_graph()
    }

    fn validate_entry_graph(&self) -> Result<()> {
        let entries: BTreeMap<_, _> = self
            .entries
            .iter()
            .map(|entry| (entry.id.as_str(), entry))
            .collect();
        let mut nested = BTreeSet::new();
        for entry in &self.entries {
            for id in &entry.children {
                ensure!(
                    entries
                        .get(id.as_str())
                        .is_some_and(|child| !child.has_credentials()),
                    "Invalid nested frontend entry"
                );
                nested.insert(id.as_str());
            }
            if let Some(target) = entry.target.as_deref() {
                ensure!(
                    entries.get(target).is_some_and(|target| {
                        !target.has_credentials() ||
                            target.route.is_some() ||
                            target.kind == FrontendKind::Modal
                    }),
                    "Invalid frontend target"
                );
                nested.insert(target);
            }
        }
        let mut expansion = Expansion {
            entries,
            visited: BTreeSet::new(),
            viable_conditions: BTreeSet::new(),
            remaining: MAX_ENTRIES,
        };
        for entry in self
            .entries
            .iter()
            .filter(|entry| !nested.contains(entry.id.as_str()))
        {
            expansion.visit(entry, &BTreeSet::new(), 1)?;
        }
        ensure!(
            expansion.visited.len() == self.entries.len(),
            "Cyclic frontend entries"
        );
        ensure!(
            expansion.viable_conditions.len() == self.entries.len(),
            "Frontend entry condition has no declared field or projected result"
        );
        Ok(())
    }
}

struct Expansion<'a> {
    entries: BTreeMap<&'a str, &'a FrontendEntry>,
    visited: BTreeSet<&'a str>,
    viable_conditions: BTreeSet<&'a str>,
    remaining: usize,
}

impl<'a> Expansion<'a> {
    fn visit(
        &mut self,
        entry: &'a FrontendEntry,
        inherited: &BTreeSet<&'a str>,
        depth: usize,
    ) -> Result<()> {
        ensure!(
            self.remaining > 0 && depth <= MAX_EXPANDED_DEPTH,
            "Frontend entry expansion exceeds its limit"
        );
        self.remaining -= 1;
        self.visited.insert(entry.id.as_str());
        if entry.condition_matches(entry.when.as_ref(), None) ||
            entry.when.as_ref().is_some_and(|condition| {
                inherited.contains(condition.field.as_str()) &&
                    condition.equals.is_bounded()
            })
        {
            self.viable_conditions.insert(entry.id.as_str());
        }
        let mut projected = inherited.clone();
        projected.extend(entry.results.iter().map(|field| field.id.as_str()));
        for id in entry.children.iter().chain(&entry.target) {
            if let Some(child) = self.entries.get(id.as_str()).copied() {
                self.visit(child, &projected, depth + 1)?;
            }
        }
        Ok(())
    }
}

impl Scalar {
    fn is_bounded(&self) -> bool {
        match self {
            Self::Text(text) => text.is_empty() || valid_label(text, 2048),
            Self::Flag(_) | Self::Number(_) => true,
        }
    }
}

impl FrontendEntry {
    fn validate(
        &self,
        descriptor: &FrontendDescriptor,
        routes: &mut BTreeSet<String>,
    ) -> Result<()> {
        ensure!(
            valid_label(&self.title, 160) &&
                optional_label(self.description.as_deref(), 2048) &&
                optional_label(self.action_label.as_deref(), 128) &&
                self.aliases.len() <= 8 &&
                (self.route.is_some() || self.aliases.is_empty()) &&
                self.fields.len() <= MAX_FIELDS &&
                self.results.len() <= MAX_FIELDS &&
                self.children.len() <= MAX_ENTRIES &&
                self.steps.len() <= 12,
            "Invalid frontend entry shape or size"
        );
        for route in self.route.iter().chain(&self.aliases) {
            let pattern = route_pattern(self, route)
                .ok_or_else(|| anyhow::anyhow!("Invalid frontend route"))?;
            ensure!(
                routes.iter().all(|other| !routes_overlap(other, &pattern)),
                "Overlapping frontend routes"
            );
            routes.insert(pattern);
        }
        ensure!(
            self.action
                .iter()
                .chain(&self.load_action)
                .all(|action| descriptor.permits_presentation_action(action)) &&
                unique_identifiers(
                    self.children.iter().map(String::as_str)
                ) &&
                unique_identifiers(
                    self.fields.iter().map(|field| field.id.as_str())
                ) &&
                unique_identifiers(
                    self.results.iter().map(|field| field.id.as_str())
                ) &&
                unique_identifiers(
                    self.steps.iter().map(|step| step.id.as_str())
                ) &&
                self.results
                    .iter()
                    .all(|field| valid_label(&field.label, 128)),
            "Invalid or unregistered frontend reference"
        );
        for step in &self.steps {
            ensure!(
                valid_label(&step.title, 160) &&
                    optional_label(step.description.as_deref(), 2048) &&
                    step.action.as_deref().is_none_or(|action| descriptor
                        .permits_presentation_action(action)) &&
                    self.condition_matches(step.when.as_ref(), None),
                "Invalid frontend step"
            );
        }
        for field in &self.fields {
            field.validate(self, descriptor)?;
        }
        Ok(())
    }

    fn has_credentials(&self) -> bool {
        self.fields
            .iter()
            .any(|field| field.kind == FieldKind::Password)
    }

    fn condition_matches(
        &self,
        when: Option<&Condition>,
        current: Option<&str>,
    ) -> bool {
        when.is_none_or(|condition| {
            current != Some(condition.field.as_str()) &&
                self.fields.iter().any(|field| {
                    field.id == condition.field &&
                        field.multiple != Some(true) &&
                        field.accepts(&condition.equals)
                })
        })
    }
}

impl FrontendField {
    fn validate(
        &self,
        entry: &FrontendEntry,
        descriptor: &FrontendDescriptor,
    ) -> Result<()> {
        let mut options = BTreeSet::new();
        ensure!(
            valid_label(&self.label, 128) &&
                optional_label(self.placeholder.as_deref(), 128) &&
                optional_label(self.help.as_deref(), 2048) &&
                self.group.as_deref().is_none_or(valid_identifier) &&
                (self.options.is_empty() || self.kind == FieldKind::Select) &&
                self.options.len() <= 64 &&
                self.options.iter().all(|option| {
                    valid_label(&option.value, 256) &&
                        valid_label(&option.label, 128) &&
                        options.insert(option.value.as_str())
                }) &&
                self.options_action.as_deref().is_none_or(|action| {
                    self.kind == FieldKind::Resource &&
                        descriptor.permits_presentation_action(action)
                }) &&
                self.step.as_deref().is_none_or(|id| entry
                    .steps
                    .iter()
                    .any(|step| step.id == id)) &&
                entry.condition_matches(self.when.as_ref(), Some(&self.id)),
            "Invalid frontend field presentation"
        );
        let multiple = self.multiple == Some(true);
        let context = self.context == Some(true);
        ensure!(
            (!multiple ||
                matches!(
                    self.kind,
                    FieldKind::Select | FieldKind::Resource
                )) &&
                (!context || self.kind != FieldKind::Password) &&
                self.default.as_ref().is_none_or(|value| !multiple &&
                    !context &&
                    self.accepts(value)) &&
                self.valid_number_bounds() &&
                (self.kind != FieldKind::Password ||
                    entry.action.is_some() ||
                    entry
                        .steps
                        .iter()
                        .any(|step| self.step.as_deref() ==
                            Some(step.id.as_str()) &&
                            step.action.is_some())),
            "Invalid frontend field constraints"
        );
        Ok(())
    }

    fn accepts(&self, value: &Scalar) -> bool {
        match (self.kind, value) {
            (FieldKind::Boolean, Scalar::Flag(_)) |
            (FieldKind::Number, Scalar::Number(_)) => true,
            (FieldKind::Integer, Scalar::Number(number)) => {
                number.is_i64() || number.is_u64()
            },
            (FieldKind::Select, Scalar::Text(text)) => {
                self.options.iter().any(|option| option.value == *text)
            },
            (
                FieldKind::Text |
                FieldKind::Email |
                FieldKind::Host |
                FieldKind::Textarea |
                FieldKind::Resource,
                Scalar::Text(text),
            ) => valid_label(text, 2048),
            _ => false,
        }
    }

    fn valid_number_bounds(&self) -> bool {
        self.min
            .iter()
            .chain(&self.max)
            .all(|number| match self.kind {
                FieldKind::Number => true,
                FieldKind::Integer => number.is_i64() || number.is_u64(),
                _ => false,
            }) &&
            self.min
                .as_ref()
                .and_then(Number::as_f64)
                .zip(self.max.as_ref().and_then(Number::as_f64))
                .is_none_or(|(min, max)| min <= max)
    }
}

fn unique_identifiers<'a>(values: impl Iterator<Item = &'a str>) -> bool {
    let mut ids = BTreeSet::new();
    values
        .into_iter()
        .all(|id| valid_identifier(id) && ids.insert(id))
}

fn valid_identifier(value: &str) -> bool {
    value.len() <= 64 &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() ||
                byte.is_ascii_digit() ||
                matches!(byte, b'_' | b'-')
        }) &&
        !matches!(
            value,
            "constructor" |
                "prototype" |
                "activation_revision" |
                "activationrevision" |
                "capability" |
                "capability_id" |
                "capabilityid" |
                "issuer" |
                "operation" |
                "revision" |
                "tenant" |
                "tenant_id" |
                "tenantid" |
                "user" |
                "user_id" |
                "userid" |
                "version"
        )
}

pub(crate) fn plain_text(
    value: &str,
    max_bytes: usize,
    multiline: bool,
) -> bool {
    let lowercase = value.to_ascii_lowercase();
    !value.trim().is_empty() &&
        value.len() <= max_bytes &&
        !value.chars().any(|ch| {
            ch.is_control() && !(multiline && matches!(ch, '\n' | '\r' | '\t'))
        }) &&
        !value.contains(['<', '>']) &&
        (if multiline {
            lowercase.match_indices("://").all(|(index, _)| {
                lowercase
                    .get(..index)
                    .is_some_and(|prefix| prefix.ends_with("https"))
            })
        } else {
            !value.contains("://")
        }) &&
        !lowercase.contains("javascript:") &&
        !lowercase.contains("data:")
}

fn valid_label(value: &str, max_bytes: usize) -> bool {
    plain_text(value, max_bytes, false)
}

fn optional_label(value: Option<&str>, max_bytes: usize) -> bool {
    value.is_none_or(|value| valid_label(value, max_bytes))
}

fn route_pattern(entry: &FrontendEntry, route: &str) -> Option<String> {
    if route.len() > 256 {
        return None;
    }
    let mut segments = route.strip_prefix('/')?.split('/');
    let namespace = segments.next()?;
    let id = segments.next()?;
    if !valid_identifier(id) ||
        matches!(id, "account" | "personalization" | "oauth" | "sso")
    {
        return None;
    }
    match namespace {
        "settings"
            if entry.kind == FrontendKind::Settings &&
                id == entry.id &&
                segments.next().is_none() =>
        {
            return Some(route.to_owned());
        },
        "extensions" => {},
        _ => return None,
    }

    let mut pattern = format!("/extensions/{id}");
    let mut parameters = BTreeSet::new();
    for segment in segments {
        pattern.push('/');
        if let Some(parameter) = segment.strip_prefix(':') {
            if !valid_identifier(parameter) || !parameters.insert(parameter) {
                return None;
            }
            pattern.push(':');
        } else if valid_identifier(segment) {
            pattern.push_str(segment);
        } else {
            return None;
        }
    }
    Some(pattern)
}

fn routes_overlap(first: &str, second: &str) -> bool {
    first.split('/').count() == second.split('/').count() &&
        first
            .split('/')
            .zip(second.split('/'))
            .all(|(left, right)| {
                left == ":" || right == ":" || left == right
            })
}
