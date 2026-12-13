//! Validated, bounded artifacts independent of storage, IAM, and execution.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const MAX_PROJECT_BYTES: usize = 2 * 1024 * 1024;
pub const MAX_FRAME: usize = MAX_PROJECT_BYTES * 5;
pub const MAX_PDF_BYTES: usize = 16 * 1024 * 1024;

const PLUGIN_DRAFT_PATH: &str = "draft.tex";

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Scope {
    Personal,
    Project,
    Tenant,
    Plugin,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Asset {
    pub path: String,
    pub data: Vec<u8>,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum VariableKind {
    Text,
    Integer,
    Boolean,
    Choice,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Variable {
    pub kind: VariableKind,
    pub required: bool,
    pub choices: Vec<String>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Template {
    pub id: String,
    pub version: String,
    pub name: String,
    pub description: String,
    pub scope: Scope,
    pub owner: String,
    pub project: Option<String>,
    pub plugin: Option<String>,
    pub entrypoint: String,
    pub assets: Vec<Asset>,
    pub variables: BTreeMap<String, Variable>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Document {
    #[serde(default)]
    pub variables: BTreeMap<String, serde_json::Value>,
    pub source: Option<String>,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Rendered {
    pub entrypoint: Vec<u8>,
    pub assets: Vec<Asset>,
}

/// Restricts object identifiers before they become storage key components.
///
/// # Errors
///
/// Returns an error unless `value` has the requested length and consists of
/// lowercase hexadecimal digits.
pub fn validate_id(value: &str, length: usize) -> Result<()> {
    ensure!(
        value.len() == length &&
            value
                .bytes()
                .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()),
        "Invalid immutable identifier"
    );
    Ok(())
}

/// Uses the same canonical tenant alphabet as Gateway without normalizing
/// aliases.
///
/// # Errors
///
/// Returns an error for an empty tenant, a tenant longer than 64 bytes, or
/// characters outside ASCII alphanumerics, underscores and hyphens.
pub fn validate_tenant(value: &str) -> Result<()> {
    ensure!(
        !value.is_empty() &&
            value.len() <= 64 &&
            value.bytes().all(
                |c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-')
            ),
        "Invalid tenant identifier"
    );
    Ok(())
}

// Validation and rendering must agree on exact, case-sensitive project
// extensions.
fn asset_extension(path: &str) -> Option<&str> {
    path.rsplit_once('.').map(|(_, extension)| extension)
}

/// Restricts asset paths to relative names inside the virtual project.
///
/// # Errors
///
/// Rejects paths with invalid components or characters, excessive length,
/// or missing or unsupported extensions.
pub fn validate_path(path: &str) -> Result<()> {
    ensure!(
        !path.is_empty() &&
            path.len() <= 192 &&
            path.split('/').all(|part| !part.is_empty() &&
                !matches!(part, "." | "..") &&
                !part.starts_with('.')),
        "Invalid asset path"
    );
    ensure!(
        path.bytes().all(|c| c.is_ascii_alphanumeric() ||
            matches!(c, b'_' | b'-' | b'.' | b'/')),
        "Invalid asset alphabet"
    );
    let extension =
        asset_extension(path).context("Asset requires an extension")?;
    ensure!(
        matches!(
            extension,
            "tex" |
                "cls" |
                "sty" |
                "bib" |
                "bst" |
                "png" |
                "jpg" |
                "jpeg" |
                "pdf" |
                "ttf" |
                "otf"
        ),
        "Unsupported asset type"
    );
    Ok(())
}

/// Escapes each scalar once so inserted values cannot be interpreted as
/// macros.
pub fn escape_text(value: &str) -> String {
    let mut result = String::with_capacity(value.len());
    for c in value.chars() {
        match c {
            '\\' => result.push_str("\\textbackslash{}"),
            '{' => result.push_str("\\{"),
            '}' => result.push_str("\\}"),
            '%' => result.push_str("\\%"),
            '&' => result.push_str("\\&"),
            '#' => result.push_str("\\#"),
            '_' => result.push_str("\\_"),
            '$' => result.push_str("\\$"),
            '^' => result.push_str("\\textasciicircum{}"),
            '~' => result.push_str("\\textasciitilde{}"),
            c if c.is_control() && c != '\n' && c != '\t' => {},
            c => result.push(c),
        }
    }
    result
}

impl Variable {
    fn render(&self, value: &serde_json::Value) -> Result<String> {
        match self.kind {
            VariableKind::Text => {
                let text = value.as_str().context("Text variable required")?;
                ensure!(text.len() <= 32768, "Text variable exceeds limit");
                Ok(escape_text(text))
            },
            VariableKind::Integer => Ok(value
                .as_i64()
                .context("Integer variable required")?
                .to_string()),
            VariableKind::Boolean => {
                Ok(if value.as_bool().context("Boolean variable required")? {
                    "true"
                } else {
                    "false"
                }
                .into())
            },
            VariableKind::Choice => {
                let text =
                    value.as_str().context("Choice variable required")?;
                ensure!(
                    self.choices.iter().any(|choice| choice == text),
                    "Unknown choice"
                );
                Ok(escape_text(text))
            },
        }
    }
}

impl Template {
    /// Binds every byte and its visibility metadata to an immutable revision.
    ///
    /// # Errors
    ///
    /// Returns an error if template validation or revision serialization
    /// fails.
    pub fn seal(&mut self) -> Result<()> {
        self.validate()?;
        self.assets.sort_by(|a, b| a.path.cmp(&b.path));
        self.version.clear();
        self.version =
            format!("{:x}", Sha256::digest(serde_json::to_vec(self)?));
        Ok(())
    }

    /// Checks that the template can be stored and rendered within its scope.
    ///
    /// # Errors
    ///
    /// Rejects invalid metadata, inconsistent scope, unsafe or excessive
    /// assets, missing entrypoints, and invalid or incompatible variables.
    pub fn validate(&self) -> Result<()> {
        validate_id(&self.id, 32)?;
        ensure!(
            !self.name.trim().is_empty() &&
                self.name.len() <= 256 &&
                self.description.len() <= 4096 &&
                !self.owner.is_empty() &&
                self.owner.len() <= 256,
            "Invalid template metadata"
        );
        ensure!(
            match self.scope {
                Scope::Personal | Scope::Tenant =>
                    self.project.is_none() && self.plugin.is_none(),
                Scope::Project =>
                    self.project
                        .as_ref()
                        .is_some_and(|id| validate_id(id, 32).is_ok()) &&
                        self.plugin.is_none(),
                Scope::Plugin =>
                    self.project.is_none() &&
                        self.plugin.as_ref().is_some_and(|id| !id
                            .is_empty() &&
                            id.len() <= 64 &&
                            id.bytes()
                                .all(|c| c.is_ascii_alphanumeric() ||
                                    c == b'-' ||
                                    c == b'_')),
            },
            "Inconsistent template scope"
        );
        ensure!(
            !self.assets.is_empty() &&
                self.assets.len() <= 64 &&
                self.variables.len() <= 64,
            "Template cardinality exceeds limit"
        );
        validate_path(&self.entrypoint)?;
        ensure!(
            asset_extension(&self.entrypoint) == Some("tex"),
            "Entrypoint must be TeX"
        );
        let mut paths = BTreeSet::new();
        let mut size = 0_usize;
        for asset in &self.assets {
            validate_path(&asset.path)?;
            ensure!(paths.insert(&asset.path), "Duplicate asset path");
            size = size.saturating_add(asset.data.len());
            ensure!(size <= MAX_PROJECT_BYTES, "Project exceeds limit");
        }
        ensure!(paths.contains(&self.entrypoint), "Missing entrypoint");
        for (name, variable) in &self.variables {
            ensure!(
                !name.is_empty() &&
                    name.len() <= 64 &&
                    name.bytes()
                        .all(|c| c.is_ascii_alphanumeric() || c == b'_'),
                "Invalid variable name"
            );
            ensure!(
                variable.choices.len() <= 64 &&
                    variable.choices.iter().all(|s| s.len() <= 256),
                "Invalid variable choices"
            );
        }
        ensure!(
            self.bound_variables()
                .all(|(_, field)| matches!(field.kind, VariableKind::Text)),
            "Bound fields require text variables"
        );
        ensure!(
            self.bound_variables().next().is_none() ||
                (self.entrypoint != PLUGIN_DRAFT_PATH &&
                    self.assets
                        .iter()
                        .any(|asset| asset.path == PLUGIN_DRAFT_PATH)),
            "Bound templates require a separate draft body"
        );
        Ok(())
    }

    /// Reserves these fields for the authenticated rendering service.
    pub fn bound_variables(
        &self,
    ) -> impl Iterator<Item = (&String, &Variable)> {
        self.variables.iter().filter(|(name, _)| {
            self.scope == Scope::Plugin &&
                (name.starts_with("project_") ||
                    name.starts_with("profile_") ||
                    name.starts_with("vault_"))
        })
    }

    /// Identifies the file replaced by submitted LaTeX without exposing
    /// bindings.
    pub fn document_source_target(&self) -> &str {
        if self.bound_variables().next().is_some() {
            PLUGIN_DRAFT_PATH
        } else {
            &self.entrypoint
        }
    }

    /// Checks a submission before the authenticated renderer resolves
    /// bindings.
    ///
    /// Validates the same file transformations and limits as rendering while
    /// retaining ownership of the source buffers with the caller.
    ///
    /// # Errors
    ///
    /// Propagates template or document validation errors from rendering with
    /// empty placeholders for server-owned fields.
    pub fn validate_submission(&self, document: &Document) -> Result<()> {
        let placeholders = self
            .bound_variables()
            .map(|(name, _)| {
                (name.clone(), serde_json::Value::String(String::new()))
            })
            .collect();
        self.process_project(document, &placeholders, |_, file, values| {
            file.measure(values)
        })
    }

    /// Renders a document without resolving server-owned variables.
    ///
    /// # Errors
    ///
    /// Returns an error for invalid templates or submissions, including a
    /// missing required server-owned variable.
    pub fn render(&self, document: &Document) -> Result<Rendered> {
        self.render_with_bindings(document, &BTreeMap::new())
    }

    /// Substitutes only original placeholders, never placeholders inside
    /// values.
    ///
    /// # Errors
    ///
    /// Rejects invalid templates, values from the wrong authority, missing
    /// or invalid variables, and source or output that violates render limits.
    pub fn render_with_bindings(
        &self,
        document: &Document,
        bindings: &BTreeMap<String, serde_json::Value>,
    ) -> Result<Rendered> {
        let mut rendered = Rendered {
            entrypoint: Vec::new(),
            assets: Vec::new(),
        };
        self.process_project(document, bindings, |path, file, values| {
            let data = file.materialize(values)?;
            let bytes = data.len();
            if let Some(path) = path {
                rendered.assets.push(Asset {
                    path: path.into(),
                    data,
                });
            } else {
                rendered.entrypoint = data;
                rendered.assets.reserve_exact(self.assets.len());
            }
            Ok(bytes)
        })?;
        Ok(rendered)
    }

    fn process_project(
        &self,
        document: &Document,
        bindings: &BTreeMap<String, serde_json::Value>,
        mut visit: impl FnMut(
            Option<&str>,
            ProjectFile<'_>,
            &BTreeMap<&str, String>,
        ) -> Result<usize>,
    ) -> Result<()> {
        self.validate()?;
        let reserved: BTreeSet<_> =
            self.bound_variables().map(|(name, _)| name).collect();
        ensure!(
            document
                .variables
                .keys()
                .all(|key| self.variables.contains_key(key) &&
                    !reserved.contains(key)) &&
                bindings.keys().all(|key| reserved.contains(key)),
            "Invalid template variable source"
        );
        let mut values = BTreeMap::new();
        for (name, variable) in &self.variables {
            let source = if reserved.contains(name) {
                bindings
            } else {
                &document.variables
            };
            let value = match source.get(name) {
                Some(value) => variable.render(value)?,
                None if variable.required => {
                    bail!("Missing required variable")
                },
                None => String::new(),
            };
            values.insert(name.as_str(), value);
        }
        let original = self
            .assets
            .iter()
            .find(|asset| asset.path == self.entrypoint)
            .context("Missing entrypoint")?;
        let body = if reserved.is_empty() {
            None
        } else {
            document.source.as_deref()
        };
        let source = if reserved.is_empty() {
            document
                .source
                .as_deref()
                .map(str::as_bytes)
                .unwrap_or(&original.data)
        } else {
            original.data.as_slice()
        };
        ensure!(
            source.len() <= MAX_PROJECT_BYTES &&
                body.is_none_or(|body| body.len() <= MAX_PROJECT_BYTES),
            "Source exceeds limit"
        );

        let mut total = visit(None, ProjectFile::tex(source)?, &values)?;
        for asset in self
            .assets
            .iter()
            .filter(|asset| asset.path != self.entrypoint)
        {
            let file = if let Some(body) =
                body.filter(|_| asset.path == PLUGIN_DRAFT_PATH)
            {
                ProjectFile::Draft(body)
            } else if matches!(
                asset_extension(&asset.path),
                Some("tex" | "cls" | "sty")
            ) {
                ProjectFile::tex(&asset.data)?
            } else {
                ProjectFile::Binary(asset)
            };
            let bytes = visit(Some(&asset.path), file, &values)?;
            total = total.saturating_add(bytes);
            ensure!(
                total <= MAX_PROJECT_BYTES,
                "Rendered project exceeds limit"
            );
        }
        Ok(())
    }
}

enum ProjectFile<'a> {
    Tex(&'a str),
    Draft(&'a str),
    Binary(&'a Asset),
}

impl<'a> ProjectFile<'a> {
    fn tex(source: &'a [u8]) -> Result<Self> {
        Ok(Self::Tex(
            std::str::from_utf8(source).context("TeX must be UTF-8")?,
        ))
    }

    fn measure(&self, values: &BTreeMap<&str, String>) -> Result<usize> {
        match self {
            Self::Tex(text) => process_tex(text, values, |_, _| {}),
            Self::Draft(text) => Ok(text.len()),
            Self::Binary(asset) => Ok(asset.data.len()),
        }
    }

    fn materialize(&self, values: &BTreeMap<&str, String>) -> Result<Vec<u8>> {
        match self {
            Self::Tex(text) => {
                let mut rendered = String::with_capacity(text.len());
                process_tex(text, values, |prefix, value| {
                    rendered.push_str(prefix);
                    rendered.push_str(value);
                })?;
                Ok(rendered.into_bytes())
            },
            Self::Draft(text) => Ok(text.as_bytes().to_vec()),
            Self::Binary(asset) => Ok(asset.data.clone()),
        }
    }
}

fn process_tex(
    mut remainder: &str,
    values: &BTreeMap<&str, String>,
    mut emit: impl FnMut(&str, &str),
) -> Result<usize> {
    let mut bytes = 0;
    let mut append = |prefix: &str, value: &str| -> Result<()> {
        bytes += prefix.len() + value.len();
        ensure!(bytes <= MAX_PROJECT_BYTES, "Rendered source exceeds limit");
        emit(prefix, value);
        Ok(())
    };
    while let Some((prefix, suffix)) = remainder.split_once("<<galadril:") {
        let (name, rest) = suffix
            .split_once(">>")
            .context("Unclosed variable placeholder")?;
        let value =
            values.get(name).context("Unknown template placeholder")?;
        append(prefix, value)?;
        remainder = rest;
    }
    append(remainder, "")?;
    Ok(bytes)
}
