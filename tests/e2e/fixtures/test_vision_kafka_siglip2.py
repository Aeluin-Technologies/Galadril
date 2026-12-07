"""The functional fixture preserves predictions from the actual encoder."""

import sys
from dataclasses import replace

import pytest
from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_inference.models.embedding.siglip import SigLIPModel
from vision_kafka_siglip2 import E2ESigLIP2Model

_SAMPLE = (
    "Invoice 537026 includes 12 units of SET OF 20 KIDS COOKIE CUTTERS "
    "(84375) at 2.10 each. Date: 2010-12-03T16:35:00. Country: Belgium."
)


def test_fixture_adds_only_business_proposals_to_a_scientific_prediction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[PredictionRequest] = []

    def result(_: SigLIPModel, request: PredictionRequest) -> PredictionResult:
        observed.append(request)
        return PredictionResult(
            model_name="siglip2",
            model_version="2.1.0",
            prediction={"embedding": [0.1, 0.9], "type": "text"},
        )

    monkeypatch.setattr(SigLIPModel, "predict", result)
    model = E2ESigLIP2Model()
    request = PredictionRequest(
        model_name="e2e_siglip2",
        features={"action": "embed_text", "text": _SAMPLE},
    )

    actual = model.predict(request)
    assert observed == [replace(request, model_name="siglip2")]
    assert actual.model_name == model.meta().name == "e2e_siglip2"
    assert actual.model_version == model.meta().version == "2.1.0"
    assert actual.prediction["embedding"] == [0.1, 0.9]
    assert actual.prediction["scientific_model"] == "siglip2"
    assert actual.prediction["gol_value"] == {
        "display_name": "retail-stock-84375"
    }
    assert actual.prediction["gol_event_value"] == {"kind": "Observation"}


def test_fixture_rejects_an_unrecognized_source() -> None:
    request = PredictionRequest(
        model_name="e2e_siglip2",
        features={"action": "embed_text", "text": "unknown text"},
    )
    with pytest.raises(ValueError, match="retail text fixture"):
        E2ESigLIP2Model().predict(request)


def test_fixture_uses_int8_encoder_on_cpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options: list[tuple[str, str, str]] = []

    def load(
        _: SigLIPModel,
        artifact_path: str,
        compute_type: str = "int8",
        device: str = "auto",
    ) -> None:
        options.append((artifact_path, compute_type, device))

    monkeypatch.setattr(SigLIPModel, "load", load)
    E2ESigLIP2Model().load("/approved-model")
    assert options == [("/approved-model", "int8", "cpu")]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
