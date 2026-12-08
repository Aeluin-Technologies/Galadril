"""Attach retail ontology proposals to genuine SigLIP2 text predictions."""

import re
from dataclasses import replace

from galadril_inference.common.types import (
    ModelMeta,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.models.embedding.siglip import SigLIPModel

_RETAIL_TEXT = re.compile(
    r"Invoice [A-Za-z0-9]{1,16} includes -?[0-9]{1,9} units of "
    r"[^\n]{1,240} \((?P<stock>[A-Za-z0-9-]{1,24})\) at "
    r"[0-9]{1,10}\.[0-9]{2} each\. Date: [0-9T:+. -]{1,35}\. "
    r"Country: [^\n]{1,60}\."
)


class E2ESigLIP2Model(SigLIPModel):
    """Use the pinned production encoder with this E2E ontology adapter."""

    def meta(self) -> ModelMeta:
        """Advertise a test-only name with the original scientific version."""
        return replace(super().meta(), name="e2e_siglip2")

    def load(
        self,
        artifact_path: str,
        compute_type: str = "int8",
        device: str = "cpu",
    ) -> None:
        """Open the common pinned quantization with the ONNX CPU provider."""
        if compute_type != "int8" or device != "cpu":
            raise ValueError(
                "The SigLIP2 fixture requires INT8 execution on CPU"
            )
        super().load(artifact_path, compute_type=compute_type, device=device)

    def download(self, target_path: str, compute_type: str = "int8") -> None:
        """Require the fixture to stage and verify every model artifact."""
        raise FileNotFoundError("The pinned SigLIP2 artifacts were not staged")

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Forward admitted retail text and project its fixture ontology values."""
        text = request.features.get("text")
        if (
            request.features.get("action") != "embed_text"
            or not isinstance(text, str)
            or (retail := _RETAIL_TEXT.fullmatch(text)) is None
        ):
            raise ValueError("Invalid retail text fixture")

        encoder = super().meta().name
        encoded = super().predict(replace(request, model_name=encoder))
        if encoded.model_name != encoder:
            raise ValueError("Unexpected scientific model identity")

        stock = retail["stock"]
        label = f"retail-stock-{stock}"
        return replace(
            encoded,
            model_name=self.meta().name,
            prediction={
                **encoded.prediction,
                "scientific_model": encoder,
                "label": label,
                "source_field": stock,
                "gol_symbol_key": "e2e.lifecycle::E2EEntity",
                "gol_value": {"display_name": label},
                "gol_event_value": {"kind": "Observation"},
            },
        )
