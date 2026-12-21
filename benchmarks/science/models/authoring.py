"""Generate reviewable GOL and DAG source without publishing or granting access."""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from galadril_pipeline.config import PipelineConfig

_MODULES = {"causrca": "science.machine", "rivers": "science.river"}
_SYMBOLS = (
    "Subject",
    "Measurement",
    "ObservationEdge",
    "ObservationState",
    "ObservationEmbedding",
    "IdentityPrototype",
    "CausalRun",
    "CausalLink",
)
_BLOCKS = ("infer", "resolve", "sink", "discover")


@dataclass(frozen=True, slots=True)
class Bundle:
    """One GOL source and JSON definition awaiting independent review."""

    ontology_id: str
    source: str
    definition: str
    blocks: tuple[str, ...] = _BLOCKS


def _access(symbol: str) -> str:
    permissions = "\n".join(
        f'        permission {local} {{ relation: "{action}"; cedar: {json.dumps(f'Gol::Action::"{action}"')}; }}'
        for local, action in (
            ("read_access", "read"),
            ("write_access", "write"),
            ("describe", "describe"),
            ("transfer", "transfer"),
            ("execute", "execute"),
        )
    )
    return f'    access {symbol} {{\n        resource: "gol_resource";\n{permissions}\n    }}'


def _source(tenant: str, owner: str) -> dict[str, object]:
    return {
        "id": "samples",
        "topic": f"{tenant}.raw.samples",
        "match_pattern": rf"^{tenant}/raw/science/[a-f0-9]{{32}}/samples\.csv$",
        "schema_path": "schemas/avro/text.avsc",
        "parser": "csv",
        "source_kind": "object_store",
        "group_id": "science",
        "content_types": ["text/csv"],
        "ingestion_block": "infer",
        "ingestion": {
            "destination": "observations",
            "ontology_id": owner,
            "symbol_key": owner + "::Subject",
            "max_bytes": 1_048_576,
            "formats": [{"media_type": "text/csv", "extensions": ["csv"]}],
            "effects": ["store", "read"],
        },
    }


class OperationalWindow(StrEnum):
    """Fixed receipt-time windows reviewed independently for live deployments."""

    QUARTER_HOUR = "15m"
    HOUR = "1h"


def _steps(
    owner: str,
    model: str,
    artifact_path: str,
    *,
    operational: OperationalWindow | None,
) -> list[dict[str, object]]:
    if operational is not None:
        bucket, window = "1s", operational.value
    elif owner == "science.river":
        bucket, window = "15m", "7d"
    else:
        bucket, window = "1s", "15m"
    subject = owner + "::Subject"
    entity = {
        "gol_transfer_symbol_key": subject,
        "entity_type": "SUBJECT",
        "modality": "measurement",
    }
    return [
        {
            "step": "infer",
            "type": "inference",
            "input_from": ["samples"],
            "ontology_required": True,
            "model": model,
            "artifact_path": artifact_path,
            "params": {"action": "embed", "gol_transfer_symbol_key": subject},
        },
        {
            "step": "resolve",
            "type": "resolve",
            "input_from": ["infer"],
            "ontology_required": True,
            "params": {
                **entity,
                "gol_state_symbol_key": owner + "::IdentityPrototype",
                "threshold": 0.85,
            },
        },
        {
            "step": "sink",
            "type": "sink",
            "connector": "postgres",
            "input_from": ["resolve"],
            "ontology_required": True,
            "params": {
                **entity,
                "state_type": "MEASUREMENT",
                "gol_symbol_key": subject,
                "gol_event_symbol_key": owner + "::Measurement",
                "gol_edge_symbol_key": owner + "::ObservationEdge",
                "gol_entity_state_symbol_key": owner + "::ObservationState",
                "gol_embedding_symbol_key": owner + "::ObservationEmbedding",
            },
        },
        {
            "step": "discover",
            "type": "causal",
            "input_from": [],
            "ontology_required": True,
            "params": {
                "trigger": "on_demand",
                "gol_transfer_symbol_key": owner + "::Measurement",
                "gol_state_symbol_key": owner + "::CausalRun",
                "gol_derived_symbol_key": owner + "::CausalLink",
                "gol_required_symbols": [owner + "::ObservationState"],
                "amarth_target_outcome": (
                    "MEASUREMENT.x59"
                    if operational and owner == "science.machine"
                    else "MEASUREMENT.x0"
                ),
                "amarth_window_size": window,
                "lookback": window,
                "bucket": bucket,
                "max_events": 1024,
                "max_states": 1024,
                "k_min": 0,
                "k_max": 0,
                "max_vertices": 32,
                "include_presence_links": False,
            },
        },
    ]


def author(
    dataset: str,
    tenant: str,
    *,
    model: str,
    artifact_path: str,
    operational: OperationalWindow | None = None,
) -> Bundle:
    """Render a scoped draft. Reject unsupported datasets and unsafe paths."""
    if (
        dataset not in _MODULES
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tenant)
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}", model)
        or not re.fullmatch(
            r"/models(?:/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}){1,4}", artifact_path
        )
    ):
        raise ValueError("Invalid benchmark deployment")
    owner = _MODULES[dataset]
    base = (
        Path(__file__).with_name("measurements.gol").read_text(encoding="utf-8")
    )
    fields = (
        base.replace("science.machine", owner, 1).rstrip().removesuffix("}")
    )
    source = fields + "\n".join(map(_access, _SYMBOLS)) + "\n}\n"
    definition = json.dumps(
        {
            "version": 1,
            "name": "observations",
            "sources": [_source(tenant, owner)],
            "pipeline": _steps(
                owner, model, artifact_path, operational=operational
            ),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    PipelineConfig.model_validate_json(definition)
    return Bundle(owner, source, definition)
