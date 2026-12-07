//! Guards Vision's inward dependencies and conventional production modules.

use std::path::Path;
use std::{fs, io};

fn inspect(path: &Path) -> io::Result<()> {
    for entry in fs::read_dir(path)? {
        let path = entry?.path();
        if path.is_dir() {
            inspect(&path)?;
        } else if path.extension().is_some_and(|ext| ext == "rs") {
            let code = fs::read_to_string(&path)?;
            let compact: String =
                code.chars().filter(|ch| !ch.is_whitespace()).collect();
            for forbidden in [
                "crate::adapters::",
                "crate::adapters{",
                "crate::gateway::",
                "crate::kafka::",
                "crate::ingress_kafka::",
                "crate::ledger_postgres::",
                "crate::runtime_journal::",
                "crate::clock::",
                "crate::schedule_proofs::",
                "crate::session::",
                "crate::wire::",
                "crate::process::",
                "vision_orchestration::wire::",
                "reqwest::",
                "sqlx::",
                "rdkafka::",
            ] {
                assert!(
                    !compact.contains(forbidden),
                    "{} uses {forbidden}",
                    path.display()
                );
            }
            for line in code.lines().filter(|line| line.starts_with("#[path"))
            {
                assert!(
                    line.contains("tests/unit/"),
                    "{}: {line}",
                    path.display()
                );
            }
        }
    }

    Ok(())
}

#[test]
fn application_and_domain_do_not_import_concrete_adapters() -> io::Result<()> {
    let source = if let (Ok(root), Ok(workspace)) = (
        std::env::var("TEST_SRCDIR"),
        std::env::var("TEST_WORKSPACE"),
    ) {
        Path::new(&root).join(workspace).join("platform/vision")
    } else {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("..")
    };

    for name in ["rust", "orchestration"] {
        for layer in ["application", "domain"] {
            inspect(&source.join(name).join("src").join(layer))?;
        }
    }

    Ok(())
}
