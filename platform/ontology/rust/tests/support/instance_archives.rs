//! Storage-format regression tests independent of deployment credentials.

use std::cell::Cell;
use std::io;

use super::instances::{ArchiveScope, InstanceArchive, InstanceReader};
use super::{ArchivePin, ArchiveReader, RangeReader};
use crate::instance::{DefinitionPin, Instance, InstanceBody};

type Test = Result<(), Box<dyn std::error::Error>>;

fn scope() -> ArchiveScope {
    ArchiveScope {
        tenant: "tenant".into(),
        workspace: "workspace".into(),
        installation: "installation".into(),
        owner_id: "owner".into(),
        capability_id: "demo.catalog".into(),
    }
}

fn instance(index: u64) -> Instance {
    Instance {
        tenant_id: "tenant".into(),
        workspace_id: "workspace".into(),
        installation_id: "installation".into(),
        instance_id: format!("00000000-0000-4000-8000-{index:012}"),
        revision: 1,
        definition: DefinitionPin {
            ontology_id: "demo.catalog".into(),
            module_version: "1.0.0".into(),
            source_revision: "a".repeat(40),
            generation: "a".repeat(32),
            sha256: "b".repeat(64),
            symbol: "Item".into(),
            kind: "entity".into(),
        },
        actor_id: "owner".into(),
        state: "active".into(),
        body: InstanceBody::default(),
    }
}

#[tokio::test]
async fn revision_binds_scope_exact_identity_and_container_kind() -> Test {
    let item = instance(1);
    let scope = scope();
    let archive = InstanceArchive::revision(&scope, &item)?;
    let bytes = archive.bytes();
    let pin = archive.pin();
    assert!(ArchiveReader::open(bytes, pin).is_err());
    let reader = InstanceReader::open(bytes, pin, &scope).await?;
    assert!(!reader.is_snapshot());
    assert!(reader.read(&item.instance_id, 1).await? == item);
    assert!(reader.read(&item.instance_id, 2).await.is_err());
    assert!(reader.read(&instance(2).instance_id, 1).await.is_err());
    assert!(
        InstanceReader::open(bytes, ArchivePin([0; 32]), &scope)
            .await
            .is_err()
    );

    for change in [
        |s: &mut ArchiveScope| s.tenant.push('x'),
        |s: &mut ArchiveScope| s.workspace.push('x'),
        |s: &mut ArchiveScope| s.installation.push('x'),
        |s: &mut ArchiveScope| s.owner_id.push('x'),
        |s: &mut ArchiveScope| s.capability_id.push('x'),
    ] {
        let mut other = scope.clone();
        change(&mut other);
        assert!(InstanceReader::open(bytes, pin, &other).await.is_err());
    }
    Ok(())
}

struct Counted<'a> {
    bytes: &'a [u8],
    fetched: &'a Cell<usize>,
}

impl RangeReader for Counted<'_> {
    fn length(&self) -> io::Result<u64> {
        self.bytes.length()
    }

    fn read_exact_at(&self, offset: u64, buffer: &mut [u8]) -> io::Result<()> {
        self.fetched.set(self.fetched.get() + buffer.len());
        self.bytes.read_exact_at(offset, buffer)
    }
}

#[tokio::test]
async fn snapshot_is_canonical_sparse_and_reloads_the_row() -> Test {
    let scope = scope();
    let mut items: Vec<_> = (0..100).map(instance).collect();
    let archive = InstanceArchive::snapshot(&scope, &items)?;
    items.reverse();
    let reversed = InstanceArchive::snapshot(&scope, &items)?;
    assert!(archive.bytes() == reversed.bytes());
    let fetched = Cell::new(0);
    let source = Counted {
        bytes: archive.bytes(),
        fetched: &fetched,
    };
    let reader = InstanceReader::open(source, archive.pin(), &scope).await?;
    assert!(reader.is_snapshot());
    let item = instance(77);
    assert!(reader.read(&item.instance_id, 1).await? == item);
    assert!(fetched.get() < archive.bytes().len() / 2);
    fetched.set(0);
    assert!(reader.read(&item.instance_id, 1).await? == item);
    assert!(fetched.get() > 0);
    Ok(())
}

#[test]
fn rejects_duplicate_identity_or_mixed_authority() {
    let scope = scope();
    let mut duplicate = instance(1);
    duplicate.revision += 1;
    assert!(
        InstanceArchive::snapshot(&scope, &[instance(1), duplicate]).is_err()
    );
    let mut foreign = instance(101);
    foreign.workspace_id.push('x');
    assert!(InstanceArchive::revision(&scope, &foreign).is_err());
    let mut delegated = instance(103);
    delegated.actor_id.push('x');
    assert!(InstanceArchive::revision(&scope, &delegated).is_err());
    assert!(
        InstanceArchive::snapshot(&scope, &[instance(1), delegated]).is_err()
    );
    let mut drift = instance(102);
    drift.definition.generation = "c".repeat(32);
    assert!(InstanceArchive::snapshot(&scope, &[instance(1), drift]).is_err());
}

#[tokio::test]
async fn every_single_byte_corruption_breaks_authenticated_revision() -> Test {
    let scope = scope();
    let item = instance(1);
    let archive = InstanceArchive::revision(&scope, &item)?;
    let mut bytes = archive.bytes().to_vec();
    for index in 0..bytes.len() {
        *bytes.get_mut(index).ok_or("offset")? ^= 1;
        if let Ok(reader) =
            InstanceReader::open(bytes.as_slice(), archive.pin(), &scope).await
        {
            assert!(
                reader.read(&item.instance_id, item.revision).await.is_err()
            );
        }
        *bytes.get_mut(index).ok_or("offset")? ^= 1;
    }
    Ok(())
}

#[test]
fn nested_object_order_cannot_change_publication_pin() -> Test {
    let scope = scope();
    let mut row = instance(1);
    row.body.fields.insert(
        "detail".into(),
        serde_json::json!({"z": [{"b": "é", "a": "x"}], "y": true}),
    );
    let first = InstanceArchive::revision(&scope, &row)?;
    row.body.fields.insert(
        "detail".into(),
        serde_json::json!({"y": true, "z": [{"a": "x", "b": "é"}]}),
    );
    let second = InstanceArchive::revision(&scope, &row)?;
    assert_eq!(first.pin(), second.pin());
    Ok(())
}

#[test]
fn refuses_missing_scope_noncanonical_identity_and_zero_revision() {
    let scope = scope();
    assert!(InstanceArchive::snapshot(&scope, &[]).is_err());
    let mut missing = scope.clone();
    missing.capability_id.clear();
    assert!(InstanceArchive::revision(&missing, &instance(1)).is_err());

    let mut malformed = instance(2);
    malformed.instance_id = malformed.instance_id.replace('-', "");
    assert!(InstanceArchive::revision(&scope, &malformed).is_err());
    let mut zero = instance(3);
    zero.revision = 0;
    assert!(InstanceArchive::revision(&scope, &zero).is_err());
}
