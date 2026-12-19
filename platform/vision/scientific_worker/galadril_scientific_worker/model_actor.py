"""One resident, serial Ray actor for a measured, operator-installed runtime."""

from __future__ import annotations

import hashlib
import json
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from galadril_inference.models.gguf_generation import GgufGeneration
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    GenerationInput,
    ModelPlan,
    ModelRoute,
    RayTarget,
    RerankingInput,
)
from pydantic import BaseModel, ConfigDict

_File = tuple[int, int, int, int, int]


def _snapshot(directory: Path) -> dict[str, _File]:
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or directory.resolve() != directory
    ):
        raise ValueError("Invalid artifact directory")
    entries: dict[str, _File] = {}
    total = 0
    for index, path in enumerate(directory.rglob("*")):
        if index >= 512:
            raise ValueError("Artifact has too many entries")
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size <= 0
            or path.suffix
            not in {".json", ".txt", ".gguf", ".onnx", ".safetensors", ".model"}
        ):
            raise ValueError("Unexpected model asset")
        total += info.st_size
        if total > 128 * 1024**3:
            raise ValueError("Artifact exceeds size limit")
        entries[path.relative_to(directory).as_posix()] = (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    if not entries:
        raise ValueError("Empty model artifact")
    return entries


@dataclass(frozen=True, slots=True)
class ArtifactSnapshot:
    """Identity of a fixed snapshot on the operator's read-only artifact mount."""

    directory: Path
    files: dict[str, _File]
    manifest: dict[str, str]

    @classmethod
    def open(cls, root: Path, digest: str) -> ArtifactSnapshot:
        """Stream each file once and match the complete, canonical manifest."""
        if not re.fullmatch(r"[a-f0-9]{64}", digest) or not root.is_absolute():
            raise ValueError("Invalid artifact address")
        directory = root / digest
        files = _snapshot(directory)
        manifest: dict[str, str] = {}
        for name in files:
            with (directory / name).open("rb") as stream:
                manifest[name] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
        canonical = json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        if hashlib.sha256(canonical).hexdigest() != digest:
            raise ValueError("Invalid artifact identity")
        result = cls(directory, files, manifest)
        result.verify()
        return result

    def verify(self) -> None:
        """Detect changed native assets including replaced memory-mapped weights."""
        if _snapshot(self.directory) != self.files:
            raise ValueError("Model assets changed")

    def verify_components(self, target: RayTarget) -> None:
        """Bind preprocessing and vocabulary independently of the complete manifest."""
        tokenizer = self.manifest.get("tokenizer.json")
        preprocessing = hashlib.sha256(target.runtime.encode()).hexdigest()
        if target.runtime == "qwen3-vl":
            preprocessing = self.manifest.get("processor_config.json") or (
                self.manifest.get("preprocessor_config.json", "")
            )
        elif target.runtime == "llama-gguf":
            if set(self.manifest) != {"model.gguf"}:
                raise ValueError("Unexpected generation assets")
            tokenizer = self.manifest["model.gguf"]
        elif target.runtime in {"qwen3", "qwen-reranker"}:
            (tokenizer,) = [
                value
                for key, value in self.manifest.items()
                if key.endswith(".gguf")
            ]
        elif target.runtime == "bge":
            if (
                not {"tokenizer.json", "onnx/model_quantized.onnx"}
                <= self.manifest.keys()
            ):
                raise ValueError("Unexpected BGE resources")
        else:
            raise ValueError("Unsupported local runtime")
        if (
            tokenizer != target.artifact.tokenizer
            or preprocessing != target.artifact.preprocessing
        ):
            raise ValueError("Invalid model components")


@dataclass(frozen=True, slots=True)
class ResidentIdentity:
    """Keep distinct tenant, binding, revision and encoder weights separate."""

    tenant: str
    capability: str
    slot: str
    origin: str
    revision: str
    contract: str
    encoder: str | None

    def superseded_by(self, incoming: ResidentIdentity) -> bool:
        """A different encoder in the same profile may still be in use."""
        return (
            self.tenant == incoming.tenant
            and self.capability == incoming.capability
            and self.slot == incoming.slot
            and (self.origin, self.revision)
            != (incoming.origin, incoming.revision)
        )


class LocalCall(BaseModel):
    """Only data and a resolved local plan cross the Ray boundary."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )
    tenant: str
    slot: str
    capability: str
    plan: ModelPlan
    input: EmbeddingInput | RerankingInput | GenerationInput

    def route(self) -> ModelRoute:
        """Select exactly the admitted role and bound its batch."""
        plan = self.plan
        if (
            self.tenant != plan.execution.tenant
            or self.slot != plan.execution.slot
            or self.capability != plan.execution.capability
        ):
            raise ValueError("Crossed model execution")
        route: ModelRoute = plan
        if isinstance(self.input, EmbeddingInput):
            profile = plan.embedding_profile
            if (
                self.capability != "embedding"
                or profile is None
                or plan.query is None
            ):
                raise ValueError("Missing encoder profile")
            if self.input.query:
                route = plan.query
            encoder = profile.query if self.input.query else profile.index
            if (
                self.input.execution_id not in {None, encoder.execution_id}
                or "text" not in encoder.modalities
                or (
                    any(self.input.images) and "image" not in encoder.modalities
                )
            ):
                raise ValueError("Incompatible encoder")
            size = len(self.input.texts)
        elif isinstance(self.input, GenerationInput):
            if (
                self.capability != "generation"
                or not isinstance(route.target, RayTarget)
                or route.target.runtime != "llama-gguf"
                or route.target.gpus != 0
                or route.definition.streaming
                or route.definition.max_batch != 1
            ):
                raise ValueError("Invalid generation operation")
            size = 1
        else:
            if self.capability != "reranking":
                raise ValueError("Invalid reranking operation")
            size = len(self.input.documents)
        if (
            not isinstance(route.target, RayTarget)
            or size > route.definition.max_batch
        ):
            raise ValueError("Invalid local target")
        if (
            route.target.runtime == "qwen3-vl"
            and route.execution.origin != "platform"
        ):
            raise ValueError("Untrusted multimodal processor")
        return route

    def identity(self) -> ResidentIdentity:
        """Scope residency to one tenant, role and immutable configuration."""
        route = self.route()
        encoder = None
        if (
            isinstance(self.input, EmbeddingInput)
            and self.plan.embedding_profile
        ):
            profile = self.plan.embedding_profile
            encoder = profile.query if self.input.query else profile.index
        return ResidentIdentity(
            tenant=self.tenant,
            capability=self.capability,
            slot=self.slot,
            origin=route.execution.origin,
            revision=route.execution.profile_revision,
            contract=route.execution.contract_sha256,
            encoder=encoder.execution_id if encoder else None,
        )


class ModelActor:
    """The driver owns this unnamed actor. Ray serializes all native calls."""

    def __init__(self, root: str) -> None:
        self._root = Path(root)
        self._snapshot: ArtifactSnapshot | None = None
        self._identity: ResidentIdentity | None = None
        from galadril_inference.models.retrieval import ResidentRetrieval

        self._runtime = ResidentRetrieval()
        self._generation: GgufGeneration | None = None

    def execute(self, payload: bytes) -> bytes:
        """Reject foreign requests and suppress native diagnostics across Ray."""
        try:
            request = LocalCall.model_validate_json(payload)
            route = request.route()
            if not isinstance(route.target, RayTarget):
                raise ValueError("Invalid target")
            identity = request.identity()
            if self._identity is None:
                snapshot = ArtifactSnapshot.open(
                    self._root, route.target.artifact.weights
                )
                snapshot.verify_components(route.target)
                self._snapshot = snapshot
                self._identity = identity
            if self._identity != identity or self._snapshot is None:
                raise ValueError("Changed model identity")
            self._snapshot.verify()
            usage: dict[str, int] = {}
            if isinstance(request.input, GenerationInput):
                if self._generation is None:
                    self._generation = GgufGeneration(
                        self._snapshot.directory,
                        route.definition.context,
                        route.target.cpus,
                    )
                answer, tokens = self._generation.complete(request.input)
                usage["total_tokens"] = tokens
                output = answer.model_dump(mode="json")
            else:
                result = self._runtime.execute(
                    self._snapshot.directory,
                    route.target,
                    request.plan,
                    request.input,
                )
                if self._runtime.total_tokens is not None:
                    usage["total_tokens"] = self._runtime.total_tokens
                output = result.model_dump(mode="json", exclude_none=True)
            self._snapshot.verify()
            return json.dumps(
                {"output": output, "usage": usage}, allow_nan=False
            ).encode()
        except Exception:
            raise ValueError("Local model unavailable") from None
