"""Optional host adapter for already scoped scientific capabilities."""

from galadril_pipeline.capabilities import CapabilityCatalog
from galadril_plugin_sdk.science import (
    ScientificOperation,
    ScientificProvider,
    scientific_providers,
)


def select(
    catalog: CapabilityCatalog,
    *,
    identifier: str,
    version: str,
    symbol: str,
    operation: ScientificOperation,
) -> ScientificProvider | None:
    """Abstain on mismatched discovery. The host still owns all execution checks."""
    return next(
        (
            entry
            for entry in scientific_providers(catalog)
            if entry.capability.id == identifier
            and entry.capability.plugin_version == version
            and entry.symbol_key == symbol
            and entry.operation == operation
        ),
        None,
    )
