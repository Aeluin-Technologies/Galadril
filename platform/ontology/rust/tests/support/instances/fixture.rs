//! One valid scoped revision shared by the instance tests.

use crate::instance::{DefinitionPin, Instance, InstanceBody};

pub(super) fn revision() -> Instance {
    Instance {
        tenant_id: "one".into(),
        workspace_id: "sample".into(),
        installation_id: "installation".into(),
        instance_id: "ac000000-0000-4000-8000-000000000001".into(),
        revision: 1,
        definition: DefinitionPin {
            ontology_id: "test.sample".into(),
            module_version: "1.0.0".into(),
            source_revision: "commit".into(),
            generation: "a".repeat(32),
            sha256: "b".repeat(64),
            symbol: "Sample".into(),
            kind: "entity".into(),
        },
        actor_id: "actor".into(),
        state: "active".into(),
        body: InstanceBody::default(),
    }
}
