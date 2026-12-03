"""Tests for user-supplied GLiNER extraction pipelines."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

import pytest
from eru.common.exceptions import ExtractionError
from eru.extractor.gliner import GlinerExtractor


class MockGlinerModel:
    """Fakes internal GLiNER tensor execution for local pipeline isolation."""

    def encode_labels(self, labels: list[str]) -> list[str]:
        return labels

    def batch_predict_with_embeds(
        self, texts: list[str], embeds: list[str], labels: list[str]
    ) -> list[list[dict[str, object]]]:
        return [
            [
                {
                    "text": "NATO",
                    "start": 0,
                    "end": 4,
                    "score": 0.95,
                    "label": "ORG",
                },
                {"score": 0.10, "start": "unused below the score floor"},
            ]
        ]


def test_native_loading_is_confined_to_local_artifacts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, bool]] = []
    devices: list[str] = []

    class MovableModel(MockGlinerModel):
        def to(self, device: str) -> MovableModel:
            devices.append(device)
            return self

    class Loader:
        @staticmethod
        def from_pretrained(
            path: str, *, local_files_only: bool = False
        ) -> MockGlinerModel:
            calls.append((path, local_files_only))
            return MovableModel()

    library = ModuleType("gliner")
    monkeypatch.setattr(library, "GLiNER", Loader, raising=False)
    monkeypatch.setitem(sys.modules, "gliner", library)

    with pytest.raises(ExtractionError):
        GlinerExtractor(labels=["ORG"], model_path=tmp_path / "missing")
    assert calls == []

    extractor = GlinerExtractor(labels=["ORG"], model_path=tmp_path)
    assert [item.text for item in extractor.extract("NATO LowConf")] == ["NATO"]
    assert calls == [(str(tmp_path), True)]
    assert devices == ["cpu"]


def test_native_loading_rejects_a_library_without_the_loader(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setitem(sys.modules, "gliner", ModuleType("gliner"))

    with pytest.raises(ExtractionError, match="GLiNER initialization failed"):
        GlinerExtractor(labels=["ORG"], model_path=tmp_path)


def test_injected_model_must_provide_embedding_prediction() -> None:
    with pytest.raises(ExtractionError, match="GLiNER initialization failed"):
        GlinerExtractor(labels=["ORG"], model=object())


@pytest.mark.parametrize("score", [float("nan"), float("inf")])
def test_extraction_rejects_nonfinite_confidence(score: float) -> None:
    class NonfiniteModel(MockGlinerModel):
        def batch_predict_with_embeds(
            self, texts: list[str], embeds: list[str], labels: list[str]
        ) -> list[list[dict[str, object]]]:
            return [
                [dict(text="NATO", start=0, end=4, score=score, label="ORG")]
            ]

    extractor = GlinerExtractor(labels=["ORG"], model=NonfiniteModel())
    with pytest.raises(ExtractionError, match="GLiNER extraction"):
        extractor.extract("NATO")


def test_extraction_rejects_a_prediction_without_a_source_span() -> None:
    extractor = GlinerExtractor(labels=["ORG"], model=MockGlinerModel())

    with pytest.raises(ExtractionError, match="GLiNER extraction") as failure:
        extractor.extract("Private evidence")

    assert "Private evidence" not in str(failure.value)


def test_extract_filters_low_confidence_tokens() -> None:
    """Verifies tokens dropping below confidence floor are rejected."""
    extractor = GlinerExtractor(
        labels=["ORG"], model=MockGlinerModel(), threshold=0.5
    )
    candidates = extractor.extract("NATO LowConf")

    assert len(candidates) == 1
    assert candidates[0].text == "NATO"
    assert candidates[0].confidence == 0.95


def test_extract_returns_empty_list_for_whitespace_payloads() -> None:
    """Verifies internal model skip path triggers on blank input."""
    extractor = GlinerExtractor(labels=["ORG"], model=MockGlinerModel())
    assert extractor.extract("   \n  ") == []


def test_extractor_initialization_failure_wraps_exception() -> None:
    """Ensures configuration errors wrap cleanly inside ExtractionError."""
    with pytest.raises(ExtractionError):
        GlinerExtractor(labels=["ORG"], model_path=None, model=None)


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
