//! Untrusted models cannot select authority, filesystem paths, or TeX
//! controls.
use std::collections::BTreeMap;

use galadril_document_compiler::domain::{
    Asset, Document, MAX_PROJECT_BYTES, Scope, Template, Variable,
    VariableKind, escape_text, validate_path,
};

#[test]
fn paths_cannot_escape_the_virtual_project() {
    for path in [
        "../secret",
        "/etc/passwd",
        "a/../../x",
        "a\\b",
        "a//b",
        "./x",
        "a/%2e%2e/x",
        "a\0b",
        "https://host/file",
        "config.json",
        "main.TEX",
        "main.TeX",
    ] {
        assert!(validate_path(path).is_err(), "{path}");
    }
    for path in [
        "main.tex",
        "recoursadmin.cls",
        "sections/information.tex",
        "logo.png",
    ] {
        assert!(validate_path(path).is_ok(), "{path}");
    }
}
#[test]
fn text_variables_never_become_tex_commands() {
    assert_eq!(
        escape_text("\\input{/etc/passwd}%&#_$^~"),
        "\\textbackslash{}input\\{/etc/passwd\\}\\%\\&\\#\\_\\$\\textasciicircum{}\\textasciitilde{}"
    );
}
fn template() -> Template {
    Template { id: "a".repeat(32), version: String::new(), name: "Letter".into(), description: "Custom class".into(), scope: Scope::Personal, owner: "actor".into(), project: None, plugin: None,
        entrypoint: "main.tex".into(), assets: vec![Asset { path: "main.tex".into(), data: b"\\documentclass{letter}\n\\begin{document}<<galadril:name>>\\end{document}".to_vec() }],
        variables: BTreeMap::from([("name".into(), Variable { kind: VariableKind::Text, required: true, choices: Vec::new() })]) }
}
#[test]
fn typed_variables_reject_missing_unknown_and_invalid_values()
-> anyhow::Result<()> {
    let template = template();
    assert!(
        template
            .render(&Document {
                variables: BTreeMap::new(),
                source: None
            })
            .is_err()
    );
    let mut values = BTreeMap::from([(
        "name".into(),
        serde_json::json!("\\write18{evil}"),
    )]);
    let rendered = template.render(&Document {
        variables: values.clone(),
        source: None,
    })?;
    assert!(!std::str::from_utf8(&rendered.entrypoint)?.contains("\\write18"));
    values.insert("other".into(), serde_json::json!(true));
    assert!(
        template
            .render(&Document {
                variables: values,
                source: None
            })
            .is_err()
    );
    Ok(())
}

fn render_value(
    kind: VariableKind,
    choices: Vec<String>,
    value: serde_json::Value,
) -> anyhow::Result<Vec<u8>> {
    let mut template = template();
    template.assets = vec![Asset {
        path: "main.tex".into(),
        data: b"<<galadril:name>>".to_vec(),
    }];
    template.variables = BTreeMap::from([(
        "name".into(),
        Variable {
            kind,
            required: true,
            choices,
        },
    )]);

    template
        .render(&Document {
            variables: BTreeMap::from([("name".into(), value)]),
            source: None,
        })
        .map(|rendered| rendered.entrypoint)
}

#[test]
fn scalar_variables_render_without_coercion() -> anyhow::Result<()> {
    let min = serde_json::json!(i64::MIN);
    let yes = serde_json::json!(true);
    let no = serde_json::json!(false);

    assert_eq!(
        render_value(VariableKind::Integer, Vec::new(), min)?,
        b"-9223372036854775808"
    );
    assert_eq!(
        render_value(VariableKind::Boolean, Vec::new(), yes)?,
        b"true"
    );
    assert_eq!(
        render_value(VariableKind::Boolean, Vec::new(), no)?,
        b"false"
    );

    assert!(
        render_value(
            VariableKind::Integer,
            Vec::new(),
            serde_json::json!("2")
        )
        .is_err()
    );
    assert!(
        render_value(
            VariableKind::Integer,
            Vec::new(),
            serde_json::json!(2.5)
        )
        .is_err()
    );
    assert!(
        render_value(
            VariableKind::Boolean,
            Vec::new(),
            serde_json::json!("false")
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn a_choice_must_match_an_allowed_value_before_escaping() -> anyhow::Result<()>
{
    let choices = vec!["A & B".into()];
    assert_eq!(
        render_value(
            VariableKind::Choice,
            choices.clone(),
            serde_json::json!("A & B")
        )?,
        br"A \& B"
    );
    assert!(
        render_value(
            VariableKind::Choice,
            choices.clone(),
            serde_json::json!("a & b")
        )
        .is_err()
    );
    assert!(
        render_value(VariableKind::Choice, choices, serde_json::json!(true))
            .is_err()
    );
    Ok(())
}

#[test]
fn text_variables_count_utf8_bytes_at_the_admission_limit()
-> anyhow::Result<()> {
    let text = "é".repeat(16_384);
    let rendered =
        render_value(VariableKind::Text, Vec::new(), serde_json::json!(text))?;
    assert_eq!(rendered, text.as_bytes());
    assert!(
        render_value(
            VariableKind::Text,
            Vec::new(),
            serde_json::json!(text + "é")
        )
        .is_err()
    );
    assert!(
        render_value(VariableKind::Text, Vec::new(), serde_json::json!(2))
            .is_err()
    );
    Ok(())
}

#[test]
fn revisions_pin_every_asset_and_cannot_alias_other_scopes()
-> anyhow::Result<()> {
    let mut first = template();
    first.seal()?;
    let mut second = first.clone();
    second.assets.push(Asset {
        path: "custom.cls".into(),
        data: b"class".to_vec(),
    });
    second.seal()?;
    assert_ne!(first.version, second.version);
    second.scope = Scope::Project;
    assert!(second.seal().is_err());
    Ok(())
}
#[test]
fn model_input_is_strict_and_has_no_identity_or_storage_selector() {
    for value in [
        serde_json::json!({"variables":{},"source":null,"tenant":"other"}),
        serde_json::json!({"variables":{},"source":null,"bucket":"secrets"}),
        serde_json::json!({"variables":{},"source":null,"command":"sh"}),
    ] {
        assert!(serde_json::from_value::<Document>(value).is_err());
    }
}

#[test]
fn class_macro_groups_are_not_variable_placeholders() -> anyhow::Result<()> {
    let mut template = template();
    template.variables.clear();
    template.assets = vec![Asset {
        path: "main.tex".into(),
        data: b"\\newcommand{\\sample}[1]{{\\bfseries #1}}".to_vec(),
    }];
    let rendered = template.render(&Document {
        variables: BTreeMap::new(),
        source: None,
    })?;
    assert_eq!(
        rendered.entrypoint,
        template
            .assets
            .first()
            .ok_or_else(|| anyhow::anyhow!("Missing asset"))?
            .data
    );
    Ok(())
}

#[test]
fn plugin_bindings_are_supplied_only_at_render_time() -> anyhow::Result<()> {
    let mut template = template();
    template.scope = Scope::Plugin;
    template.plugin = Some("fixture".into());
    let variable = template
        .variables
        .remove("name")
        .ok_or_else(|| anyhow::anyhow!("Missing fixture variable"))?;
    template.variables.insert("profile_name".into(), variable);
    template.assets.retain(|asset| asset.path != "main.tex");
    template.assets.extend([
        Asset {
            path: "main.tex".into(),
            data: br"\input{information}\input{draft}".to_vec(),
        },
        Asset {
            path: "draft.tex".into(),
            data: b"Default body".to_vec(),
        },
    ]);
    template.assets.push(Asset {
        path: "information.tex".into(),
        data: b"<<galadril:profile_name>>".to_vec(),
    });
    let draft = Document {
        variables: BTreeMap::new(),
        source: Some("Generated body".into()),
    };
    assert_eq!(template.document_source_target(), "draft.tex");
    template.validate_submission(&draft)?;
    assert!(template.render(&draft).is_err());
    let forged = Document {
        variables: BTreeMap::from([(
            "profile_name".into(),
            serde_json::json!("forged"),
        )]),
        source: draft.source.clone(),
    };
    assert!(template.validate_submission(&forged).is_err());
    let rendered = template.render_with_bindings(
        &draft,
        &BTreeMap::from([("profile_name".into(), serde_json::json!("A & B"))]),
    )?;
    let asset = rendered
        .assets
        .iter()
        .find(|asset| asset.path == "information.tex")
        .ok_or_else(|| anyhow::anyhow!("Missing information"))?;
    assert_eq!(asset.data, b"A \\& B");
    assert_eq!(rendered.entrypoint, br"\input{information}\input{draft}");
    assert!(
        rendered
            .assets
            .iter()
            .any(|asset| asset.path == "draft.tex" &&
                asset.data == b"Generated body")
    );
    Ok(())
}

#[test]
fn ordinary_template_source_targets_the_discovered_entrypoint()
-> anyhow::Result<()> {
    let mut template = template();
    let original = template
        .assets
        .iter_mut()
        .find(|asset| asset.path == template.entrypoint)
        .ok_or_else(|| anyhow::anyhow!("Missing fixture entrypoint"))?;
    original.path = "custom-entry.tex".into();
    template.entrypoint = original.path.clone();
    assert_eq!(template.document_source_target(), "custom-entry.tex");
    let rendered = template.render(&Document {
        variables: BTreeMap::from([(
            "name".into(),
            serde_json::json!("Example"),
        )]),
        source: Some("Requested content".into()),
    })?;
    assert_eq!(rendered.entrypoint, b"Requested content");
    Ok(())
}

#[test]
fn submission_checks_the_aggregate_size_of_transformed_and_verbatim_assets()
-> anyhow::Result<()> {
    let mut template = template();
    let placeholder = b"<<galadril:name>>";
    let mut source = placeholder.to_vec();
    source.resize(40, b' ');
    let expanded = "&".repeat(16);
    let rendered_source_bytes = source.len() - placeholder.len() + 32;
    let image_bytes = MAX_PROJECT_BYTES - rendered_source_bytes;
    template.assets = vec![
        Asset {
            path: "main.tex".into(),
            data: source,
        },
        Asset {
            path: "letter.png".into(),
            data: vec![0xff; image_bytes],
        },
    ];
    let document = Document {
        variables: BTreeMap::from([(
            "name".into(),
            serde_json::json!(expanded),
        )]),
        source: None,
    };

    template.validate_submission(&document)?;
    let rendered = template.render(&document)?;
    assert_eq!(rendered.entrypoint.len(), rendered_source_bytes);
    match rendered.assets.as_slice() {
        [asset] => {
            assert_eq!(asset.data.len(), image_bytes);
            assert!(asset.data.iter().all(|byte| *byte == 0xff));
        },
        _ => anyhow::bail!("Expected one verbatim asset"),
    }

    let asset = template
        .assets
        .iter_mut()
        .find(|asset| asset.path == "letter.png")
        .ok_or_else(|| anyhow::anyhow!("Missing fixture image"))?;
    asset.data.push(0xff);
    for result in [
        template.validate_submission(&document),
        template.render(&document).map(|_| ()),
    ] {
        assert_eq!(
            result.err().map(|error| error.to_string()).as_deref(),
            Some("Rendered project exceeds limit")
        );
    }
    Ok(())
}

#[test]
fn submission_checks_text_supporting_files_after_the_entrypoint() {
    for (bytes, expected) in [
        (
            b"<<galadril:name".as_slice(),
            "Unclosed variable placeholder",
        ),
        (
            b"<<galadril:unknown>>".as_slice(),
            "Unknown template placeholder",
        ),
        (&[0xff], "TeX must be UTF-8"),
    ] {
        let mut template = template();
        template.assets.push(Asset {
            path: "letter.cls".into(),
            data: bytes.to_vec(),
        });
        let document = Document {
            variables: BTreeMap::from([(
                "name".into(),
                serde_json::json!("Alice"),
            )]),
            source: None,
        };
        for result in [
            template.validate_submission(&document),
            template.render(&document).map(|_| ()),
        ] {
            assert_eq!(
                result.err().map(|error| error.to_string()).as_deref(),
                Some(expected)
            );
        }
    }
}

#[test]
fn vault_text_is_reserved_and_escaped_in_the_installed_template()
-> anyhow::Result<()> {
    let mut template = template();
    template.scope = Scope::Plugin;
    template.plugin = Some("fixture".into());
    let field = template
        .variables
        .remove("name")
        .ok_or_else(|| anyhow::anyhow!("Missing text variable"))?;
    template.variables.insert("vault_annotation".into(), field);
    template.assets = vec![
        Asset {
            path: "main.tex".into(),
            data: br"<<galadril:vault_annotation>>\input{draft}".to_vec(),
        },
        Asset {
            path: "draft.tex".into(),
            data: b"Review".to_vec(),
        },
    ];
    let mut draft = Document {
        variables: BTreeMap::new(),
        source: None,
    };
    template.validate_submission(&draft)?;
    assert!(template.render(&draft).is_err());
    let fields = BTreeMap::from([(
        "vault_annotation".into(),
        serde_json::json!("A & B"),
    )]);
    let rendered = template.render_with_bindings(&draft, &fields)?;
    assert_eq!(rendered.entrypoint, br"A \& B\input{draft}");
    draft.variables = fields;
    assert!(template.validate_submission(&draft).is_err());
    Ok(())
}
