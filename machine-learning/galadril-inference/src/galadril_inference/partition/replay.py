"""Canonical cache and replay identities for externally authorized snapshots."""

import json
from dataclasses import dataclass
from hashlib import sha256

from galadril_inference.common.types import ModelMeta

from .contracts import Capabilities, Estimate, Node, Plan, Report, Snapshot

type Cut = dict[str, tuple[Node, Estimate | None]]


def digest(value: object) -> str:
    """Hash canonical JSON, preserving input order and scalar identity."""
    return sha256(
        json.dumps(
            value, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class ReplayIdentity:
    """Bind immutable input coordinates separately from mutable cut decisions."""

    model: str
    version: str
    namespace: str
    data_digest: str
    replay_digest: str

    @classmethod
    def bind(
        cls,
        meta: ModelMeta,
        limits: Capabilities,
        plan: Plan,
        snapshot: Snapshot,
        scope: str,
    ) -> "ReplayIdentity":
        """Preserve the persisted ordering of both fingerprint payloads."""
        capabilities = (
            limits.model_dump(mode="json", exclude={"kinds", "required"}),
            sorted(limits.kinds),
            sorted(limits.required),
        )
        namespace = digest(
            [
                scope,
                meta.name,
                meta.version,
                meta.tags,
                plan.features,
                plan.forecast.model_dump() if plan.forecast else None,
                plan.crossed,
                *capabilities,
            ]
        )
        data_digest = digest(snapshot.root)
        replay_digest = digest(
            [
                meta.name,
                meta.tags,
                plan.model_dump(exclude={"overrides"}),
                *capabilities,
            ]
        )
        return cls(
            meta.name, meta.version, namespace, data_digest, replay_digest
        )

    def accepts(
        self, branch: Report, limits: Capabilities, plan: Plan, node_bytes: int
    ) -> bool:
        """Check model, plan, transfer and source pins before indexing a cut."""
        return (
            branch.model == self.model
            and branch.version == self.version
            and branch.data_digest == self.data_digest
            and branch.methods == limits.methods()
            and branch.node_bytes == node_bytes
            and branch.replay_digest == self.replay_digest
            and len(branch.nodes) <= min(plan.budget, limits.max_nodes)
            and len(branch.model_dump_json().encode()) <= 524288
        )


def _replay_index(
    report: Report, limits: Capabilities, plan: Plan
) -> dict[str, tuple[Node, Estimate | None]]:
    """Reconstruct incoming dependencies for host-verified, pre-reconciliation estimates."""
    if not limits.reusable or limits.reconcile:
        return {}
    indexed: dict[str, tuple[Node, Estimate | None]] = {}
    previous: dict[str, Estimate] = {}
    root = report.nodes[0]
    for node in report.nodes:
        context = None
        if node.key in indexed:
            raise ValueError("Duplicate prior node")
        if node.parent is not None:
            if node.parent not in indexed:
                raise ValueError("Missing prior parent")
            if limits.context == "parent":
                context = indexed[node.parent][0].estimate
            elif limits.context == "shared":
                context = root.estimate
            elif limits.context == "previous" and node.depth == len(plan.axes):
                context = previous.get(node.parent)
                previous[node.parent] = node.estimate
        indexed[node.key] = (node, context)
    return indexed


def restore_cut(
    prior: Report | tuple[Report, ...] | None,
    identity: ReplayIdentity,
    plan: Plan,
    limits: Capabilities,
    node_bytes: int,
) -> Cut:
    """Combine compatible estimates only after reconstructing inbound contexts."""
    branches = (prior,) if isinstance(prior, Report) else prior
    if branches is not None and not 1 <= len(branches) <= 4:
        raise ValueError("Invalid branch count")
    replay: dict[str, tuple[Node, Estimate | None]] = {}
    for branch in branches or ():
        if not identity.accepts(branch, limits, plan, node_bytes):
            raise ValueError("Incompatible prior report")
        for key, (node, context) in _replay_index(branch, limits, plan).items():
            # The worker may have taken a different cut at the same node.
            # Decisions are recomputed by the receiving scheduler.
            canonical = node.model_copy(update={"decision": "leaf"})
            candidate = (canonical, context)
            if replay.setdefault(key, candidate) != candidate:
                raise ValueError("Conflicting branch estimates")
    return replay
