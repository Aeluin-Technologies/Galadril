//! Offline characterization of GOL's standard modules and protected history.

mod records;
mod security;
#[cfg(test)]
mod tests;

use std::error::Error;
use std::io::{self, Write};

use galadril_ontology::archive::{
    ArchiveReader, CompiledArchive, compile_archive,
};
use galadril_ontology::authorization::{
    AuthorityRevision, CedarInput, Flow, RelationshipInput,
    SecurityEnvironment,
};
use galadril_ontology::knowledge::standard_sources;
use galadril_ontology::semantic::{Environment, Project, analyze_project};
use galadril_ontology::syntax::parse_sources;
use galadril_ontology::{
    Classification, ExternalTypeRegistry, ModuleVersion, Version,
    VersionedName,
};
use serde_json::json;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

fn operations() -> Result<ModuleVersion> {
    Ok(ModuleVersion::new(
        "gol.operations".parse()?,
        Version::new(1, 0, 0),
    ))
}

fn standard_project() -> Result<Project> {
    let modules = parse_sources(standard_sources())
        .collect::<std::result::Result<Vec<_>, _>>()?;
    let registry = ExternalTypeRegistry::default();
    let project = analyze_project(&modules, &Environment::new(&registry))?;
    for (name, count) in [("Assess", 1), ("Convert", 3)] {
        let target = operations()?.reference(name.parse()?);
        if project
            .effects()
            .get(&target)
            .is_none_or(|reads| reads.len() != count)
        {
            return Err("standard action effect count changed".into());
        }
    }
    Ok(project)
}

fn authority(name: &str, tag: u8) -> Result<AuthorityRevision> {
    Ok(AuthorityRevision::new(
        VersionedName::new(name.parse()?, Version::new(1, 0, 0)),
        [tag; 32],
    ))
}

fn closed_profile() -> Result<SecurityEnvironment> {
    let mut profile = SecurityEnvironment::new(
        authority("fixture.profile", 1)?,
        Flow::new(Classification::Restricted),
    );
    profile.relationship = Some(RelationshipInput::new(
        authority("fixture.relationship", 2)?,
        authority("fixture.bridge", 3)?,
    ));
    let mut cedar = CedarInput::new(
        authority("fixture.cedar", 4)?,
        "IAM::Actor".parse()?,
        "",
    );
    cedar.schemas.push("namespace IAM { entity Actor; }".into());
    profile.cedar = Some(cedar);
    Ok(profile)
}

fn compile_standard() -> Result<CompiledArchive> {
    let archive = compile_archive(&standard_project()?, &closed_profile()?)?;
    let reader = ArchiveReader::open(archive.bytes(), archive.pin())?;
    let versions = reader.versions();
    if versions != archive.versions() || versions.ontologies.len() != 4 {
        return Err("unexpected archive versions".into());
    }
    for module in [
        "gol.foundation",
        "gol.measurement",
        "gol.evidence",
        "gol.operations",
    ] {
        let expected =
            ModuleVersion::new(module.parse()?, Version::new(1, 0, 0));
        if !versions.ontologies.contains(&expected) {
            return Err("missing standard module version".into());
        }
    }
    Ok(archive)
}

fn run_baseline() -> Result<serde_json::Value> {
    let archive = compile_standard()?;
    records::check_clocks()?;
    security::check_history()?;
    Ok(json!({
        "fixture": "gol-secured-history/v1",
        "archive_pin_bytes": archive.pin().0,
        "scope": "synthetic-offline",
        "status": "passed"
    }))
}

fn main() -> Result<()> {
    writeln!(io::stdout().lock(), "{}", run_baseline()?)?;
    Ok(())
}
