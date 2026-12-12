"""An approved owner, release and sample revision for SDK wire tests."""

from collections.abc import Awaitable, Callable

import pytest
from galadril_plugin_runtime.instances import InstanceSettings
from galadril_plugin_sdk.frontend import BusinessContext
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
)


@pytest.fixture
def settings() -> InstanceSettings:
    return InstanceSettings(
        gateway_url="https://gateway/graphql",
        tenant_id="tenant",
        actor_id="actor",
        capability_id="neutral.algorithm.sample",
        version="1.0.0",
        installation_id="bee44112-2646-4bc8-ac87-ebd615cdf542",
        workspace_id="bee44112-2646-4bc8-ac87-ebd615cdf541",
        context=BusinessContext(
            version=1,
            ontology_id="neutral.inventory",
            roots=("Sample",),
            documents=True,
            max_nodes=2,
        ),
    )


@pytest.fixture
def sample(settings: InstanceSettings) -> Instance:
    return Instance(
        tenant_id=settings.tenant_id,
        actor_id=settings.actor_id,
        installation_id=settings.installation_id,
        workspace_id=settings.workspace_id,
        instance_id="bee44112-2646-4bc8-ac87-ebd615cdf540",
        revision=1,
        definition=DefinitionPin(
            ontology_id=settings.context.ontology_id,
            module_version="1.0.0",
            source_revision="rev1",
            generation="a" * 32,
            sha256="b" * 64,
            symbol="Sample",
            kind="entity",
        ),
        body=InstanceBody(fields={"name": "sensitive"}, documents=("c" * 32,)),
        state="active",
    )


@pytest.fixture
def approved(sample: Instance, alternate_id: str) -> InstanceCommit:
    return InstanceCommit(
        instance_id=sample.instance_id,
        request_id=alternate_id,
        expected_revision=0,
        definition=sample.definition,
        body=sample.body,
    )


@pytest.fixture
def alternate_id() -> str:
    return "bee44112-2646-4bc8-ac87-ebd615cdf543"


@pytest.fixture
def credential() -> Callable[[], Awaitable[str]]:
    async def provide() -> str:
        return "scoped-credential"

    return provide
