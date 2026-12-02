"""Published ontology requirements enforced before invoking step handlers."""

from collections.abc import Mapping, Sequence
from typing import cast

from galadril_ontology import GolBlockContract, GolSymbolKind
from galadril_pipeline.config import PipelineStep

from galadril_vision.application.errors import CommandProcessingError


def _string_array(value: object, parameter: str) -> Sequence[str]:
    """Accept the two sequence shapes used by published block parameters."""
    if isinstance(value, (list, tuple)):
        entries = cast(Sequence[object], value)
        if all(isinstance(item, str) for item in entries):
            return cast(Sequence[str], entries)
    raise CommandProcessingError(f"{parameter} must be an array of strings")


def ontology_contract(step: PipelineStep) -> GolBlockContract:
    """Compiles explicit block requirements with safe step-kind defaults."""
    parameters = cast(Mapping[str, object], step.params.model_extra or {})
    if any(key.startswith("ontology_") for key in parameters):
        raise CommandProcessingError(
            "Legacy ontology parameters are unsupported"
        )
    required = _string_array(
        parameters.get("gol_required_symbols", ()), "gol_required_symbols"
    )
    allowed = parameters.get("gol_allowed_kinds")
    if allowed is None:
        allowed_kinds = tuple(GolSymbolKind)
    else:
        kinds = _string_array(allowed, "gol_allowed_kinds")
        try:
            allowed_kinds = tuple(GolSymbolKind(kind) for kind in kinds)
        except ValueError as error:
            raise CommandProcessingError(
                "gol_allowed_kinds contains an unsupported resource kind"
            ) from error

    state_key = parameters.get("gol_state_symbol_key")
    derived_key = parameters.get("gol_derived_symbol_key")
    release_keys = tuple(
        parameters[key]
        for key in (
            "gol_transfer_symbol_key",
            "gol_symbol_key",
            "gol_event_symbol_key",
            "gol_edge_symbol_key",
            "gol_entity_state_symbol_key",
            "gol_embedding_symbol_key",
        )
        if key in parameters and parameters[key] is not None
    )
    if any(
        value is not None and not isinstance(value, str)
        for value in (state_key, derived_key, *release_keys)
    ):
        raise CommandProcessingError(
            "GOL effect targets must be symbol selectors"
        )
    return GolBlockContract(
        state_symbol_key=cast(str | None, state_key),
        derived_symbol_key=cast(str | None, derived_key),
        required_symbol_keys=(*required, *cast(tuple[str, ...], release_keys)),
        allowed_kinds=allowed_kinds,
    )
