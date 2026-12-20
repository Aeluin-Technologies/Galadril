"""Exercise Eru relation requests and artifact ownership with offline backends."""

import asyncio
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from types import ModuleType

import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.text import eru
from pydantic import BaseModel


@dataclass(slots=True)
class _Gliner:
    encoded: list[tuple[str, ...]] = field(default_factory=list)
    placed: list[str] = field(default_factory=list)
    encoding_started: Event = field(default_factory=Event)
    other_encoding_started: Event = field(default_factory=Event)
    resume_encoding: Event | None = None

    def to(self, device: str) -> "_Gliner":
        self.placed.append(device)
        return self

    def encode_labels(self, labels: list[str]) -> tuple[str, ...]:
        current = tuple(labels)
        self.encoded.append(current)
        if self.resume_encoding is not None and current == ("PERSON",):
            self.encoding_started.set()
            assert self.resume_encoding.wait(5)
        else:
            self.other_encoding_started.set()
        return current

    def batch_predict_with_embeds(
        self, texts: list[str], embeddings: object, labels: list[str]
    ) -> list[list[dict[str, object]]]:
        assert embeddings == tuple(labels)
        [text] = texts
        [label] = labels
        return [
            [
                {
                    "text": text,
                    "start": 0,
                    "end": len(text),
                    "score": 0.9,
                    "label": label,
                }
            ]
        ]


class _Scribe:
    def __init__(self) -> None:
        self.tenants: list[str] = []
        self.started = Event()
        self.closed = Event()
        self.resume: Event | None = None

    def for_tenant(self, tenant: str) -> "_Scribe":
        self.tenants.append(tenant)
        return self

    def __call__[T: BaseModel](
        self, prompt: str, schema: type[T], *, max_new_tokens: int
    ) -> T:
        assert not self.closed.is_set()
        self.started.set()
        if self.resume is not None:
            assert self.resume.wait(5)
        assert not self.closed.is_set()

        match schema.__name__:
            case "ReferenceResolution":
                return schema.model_validate({"clusters": []})
            case "SemanticNormalization":
                return schema.model_validate({"entities": []})
            case _:
                pytest.fail(f"Unexpected structured request: {schema.__name__}")

    def close(self) -> None:
        self.closed.set()


@dataclass(slots=True)
class _OfflineBackends:
    artifact: Path
    loads: list[tuple[Path, bool, str]] = field(default_factory=list)
    gliners: list[_Gliner] = field(default_factory=list)
    scribes: list[_Scribe] = field(default_factory=list)

    def from_pretrained(
        self,
        path: str,
        *,
        local_files_only: bool = False,
        map_location: str = "cpu",
    ) -> _Gliner:
        self.loads.append((Path(path), local_files_only, map_location))
        gliner = _Gliner()
        self.gliners.append(gliner)
        return gliner

    def scribe(self, _endpoint: str) -> _Scribe:
        scribe = _Scribe()
        self.scribes.append(scribe)
        return scribe


class _GlinerModule(ModuleType):
    def __init__(self, backends: object) -> None:
        super().__init__("gliner")
        self.GLiNER = backends


@pytest.fixture
def offline_backends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> _OfflineBackends:
    """Intercept the public dependency factory without importing GLiNER."""
    artifact = tmp_path / "gliner2"
    artifact.mkdir()
    backends = _OfflineBackends(artifact)
    monkeypatch.setitem(sys.modules, "gliner", _GlinerModule(backends))
    monkeypatch.setattr(eru, "ScribeJsonModel", backends.scribe)
    return backends


def _request(text: str, label: str) -> PredictionRequest:
    return PredictionRequest(
        model_name="eru",
        features={"text": text, "entity_labels": [label], "tenant": "forged"},
        authenticated_tenant="owner",
    )


def test_relation_configuration_preserves_explicit_and_default_endpoints() -> (
    None
):
    definitions, constraints = eru.parse_relation_config(
        [
            {
                "name": "employed_by",
                "description": "Identifies the employer.",
                "allowed_targets": ["ORGANIZATION"],
            }
        ],
        ["PERSON", "ORGANIZATION"],
        ["CONCEPT"],
    )

    [definition] = definitions
    [constraint] = constraints
    assert definition.name == constraint.relation == "employed_by"
    assert constraint.allowed_source == {"PERSON", "ORGANIZATION", "CONCEPT"}
    assert constraint.allowed_target == {"ORGANIZATION"}


def test_relation_configuration_rejects_coerced_relation_names() -> None:

    with pytest.raises(SchemaValidationError):
        eru.parse_relation_config(
            [{"name": 42, "description": "An invalid relation."}], [], []
        )


@pytest.mark.parametrize(
    "configured",
    [
        "GALADRIL_MODEL_GATEWAY_URL",
        "GALADRIL_MODEL_WORKLOAD_KEY_FILE",
        "GALADRIL_MODEL_RAY_BIND",
        "GALADRIL_MODEL_RAY_KEY_FILE",
    ],
)
def test_managed_eru_never_initializes_legacy_weights(
    monkeypatch: pytest.MonkeyPatch,
    offline_backends: _OfflineBackends,
    configured: str,
) -> None:
    monkeypatch.setenv(configured, "")
    model = eru.EruExtractorModel()
    with pytest.raises(ModelLoadError, match="managed"):
        model.load(str(offline_backends.artifact.parent))
    assert not offline_backends.loads
    assert not offline_backends.scribes


def test_model_reuses_local_weights_and_encodes_every_request(
    offline_backends: _OfflineBackends,
) -> None:
    model = eru.EruExtractorModel()
    model.load(str(offline_backends.artifact.parent))
    try:
        for text, label in [
            ("Alice", "PERSON"),
            ("Paris", "PLACE"),
            ("Bob", "PERSON"),
        ]:
            result = model.predict(_request(text, label))
            assert result.prediction == {
                "entities": [{"id": "ent_0", "text": text, "type": label}],
                "relations": [],
            }
    finally:
        model.cleanup()

    assert offline_backends.loads == [(offline_backends.artifact, True, "cpu")]
    [backend] = offline_backends.gliners
    assert backend.encoded == [("PERSON",), ("PLACE",), ("PERSON",)]
    assert backend.placed == []
    assert offline_backends.scribes[0].closed.is_set()
    assert offline_backends.scribes[0].tenants == ["owner"] * 3


def test_features_cannot_authorize_scribe(
    offline_backends: _OfflineBackends,
) -> None:
    model = eru.EruExtractorModel()
    model.load(str(offline_backends.artifact.parent))
    try:
        with pytest.raises(SchemaValidationError, match="tenant"):
            model.predict(
                PredictionRequest(
                    model_name="eru",
                    features={
                        "text": "Alice",
                        "authenticated_tenant": "forged",
                    },
                )
            )
        assert not offline_backends.gliners[0].encoded
        assert not offline_backends.scribes[0].tenants
    finally:
        model.cleanup()


def test_concurrent_requests_keep_label_encoding_and_native_extraction_together(
    offline_backends: _OfflineBackends,
) -> None:
    model = eru.EruExtractorModel()
    model.load(str(offline_backends.artifact.parent))
    try:
        [backend] = offline_backends.gliners
        resume_encoding = Event()
        backend.resume_encoding = resume_encoding
        second_started = Event()
        [scribe] = offline_backends.scribes
        resume_scribe = Event()
        scribe.resume = resume_scribe

        def second_prediction() -> object:
            second_started.set()
            return model.predict(_request("Paris", "PLACE")).prediction

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(model.predict, _request("Alice", "PERSON"))
            try:
                assert backend.encoding_started.wait(5)
                second = workers.submit(second_prediction)
                assert second_started.wait(5)
                assert not backend.other_encoding_started.wait(0.15)
                resume_encoding.set()

                assert scribe.started.wait(5)
                assert backend.other_encoding_started.wait(5)
            finally:
                resume_encoding.set()
                resume_scribe.set()

            assert first.result(timeout=5).prediction["entities"] == [
                {"id": "ent_0", "text": "Alice", "type": "PERSON"}
            ]
            assert second.result(timeout=5) == {
                "entities": [{"id": "ent_0", "text": "Paris", "type": "PLACE"}],
                "relations": [],
            }
    finally:
        model.cleanup()

    assert len(offline_backends.loads) == 1
    assert backend.encoded == [("PERSON",), ("PLACE",)]


def test_cleanup_waits_for_prediction_after_the_async_waiter_is_cancelled(
    offline_backends: _OfflineBackends,
) -> None:
    model = eru.EruExtractorModel()
    model.load(str(offline_backends.artifact.parent))
    [scribe] = offline_backends.scribes
    release = Event()
    cleanup_started = Event()
    scribe.resume = release

    def cleanup() -> None:
        cleanup_started.set()
        model.cleanup()

    async def cancel_waiter() -> None:
        worker = asyncio.create_task(
            asyncio.to_thread(model.predict, _request("Alice", "PERSON"))
        )
        try:
            assert await asyncio.to_thread(scribe.started.wait, 5)
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

            cleanup_worker = asyncio.create_task(asyncio.to_thread(cleanup))
            assert await asyncio.to_thread(cleanup_started.wait, 5)
            assert not await asyncio.to_thread(scribe.closed.wait, 0.15)
        finally:
            release.set()

        await asyncio.wait_for(cleanup_worker, timeout=5)

    asyncio.run(cancel_waiter())

    assert scribe.closed.is_set()
    with pytest.raises(ModelLoadError, match="not loaded"):
        model.predict(_request("Paris", "PLACE"))


def test_model_rejects_empty_labels_before_native_encoding(
    offline_backends: _OfflineBackends,
) -> None:
    model = eru.EruExtractorModel()
    model.load(str(offline_backends.artifact.parent))
    try:
        request = PredictionRequest(
            model_name="eru",
            features={"text": "Alice", "entity_labels": []},
            authenticated_tenant="owner",
        )
        with pytest.raises(SchemaValidationError, match="entity_labels"):
            model.predict(request)
    finally:
        model.cleanup()

    [backend] = offline_backends.gliners
    assert backend.encoded == []


def test_incompatible_local_model_does_not_publish_a_runtime(
    monkeypatch: pytest.MonkeyPatch, offline_backends: _OfflineBackends
) -> None:
    class _IncompatibleFactory:
        def from_pretrained(
            self, path: str, *, local_files_only: bool, map_location: str
        ) -> object:
            assert Path(path) == offline_backends.artifact
            assert local_files_only and map_location == "cpu"
            return object()

    monkeypatch.setitem(
        sys.modules, "gliner", _GlinerModule(_IncompatibleFactory())
    )
    model = eru.EruExtractorModel()

    with pytest.raises(ModelLoadError, match="local GLiNER"):
        model.load(str(offline_backends.artifact.parent))

    assert offline_backends.scribes == []
    with pytest.raises(ModelLoadError, match="not loaded"):
        model.predict(_request("Alice", "PERSON"))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
