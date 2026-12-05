"""Promptable segmentation and detection comparison."""

import asyncio
from pathlib import Path
from typing import Annotated

import cv2
import numpy as np
from cv2.typing import MatLike
from galadril_inference import (
    InferenceEngine,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.loading.loader import ArtifactLoader
from pydantic import BaseModel, Field, FiniteFloat


class HuggingFaceMockLoader(ArtifactLoader):
    async def resolve(self, model_name: str, version: str) -> str:
        return f"{model_name}_models"

    async def exists(self, model_name: str, version: str) -> bool:
        return model_name in ("grounded_sam", "owlv2")

    async def upload(
        self, model_name: str, version: str, local_path: str
    ) -> None:
        pass


EXAMPLES_DIR = Path(__file__).parent.resolve()
IMAGE_PATH = EXAMPLES_DIR / "images" / "military_camp.png"
OUTPUT_PATH_DINO = EXAMPLES_DIR / "images" / "military_camp_detected-dino.png"
OUTPUT_PATH_OWL = EXAMPLES_DIR / "images" / "military_camp_detected-owl.png"

COLORS = {
    "soldier": (0, 255, 0),
    "tent": (0, 0, 255),
    "satellite dish": (255, 0, 0),
    "default": (255, 255, 0),
}


type _Byte = Annotated[int, Field(ge=0, le=255)]
type _Box = Annotated[list[FiniteFloat], Field(min_length=4, max_length=4)]


class _Detection(BaseModel):
    box: _Box
    score: FiniteFloat
    mask: list[list[_Byte]] | None = None


class _Concept(BaseModel):
    count: int
    instances: list[_Detection]


class _Segmentation(BaseModel):
    total_objects: int
    concepts: dict[str, _Concept]


def draw_and_save_predictions(
    image_bgr: MatLike,
    result: PredictionResult,
    output_path: Path,
    model_name: str,
) -> None:
    """Write rendered detections without modifying the original image.

    Raises:
        ValueError: If the prediction contains malformed detections.
        OSError: If OpenCV cannot write the rendered image.
    """
    segmentation = _Segmentation.model_validate(result.prediction, strict=True)
    canvas = image_bgr.copy()

    print(
        f"\n[{model_name}] Total objects found: {segmentation.total_objects} "
        f"(Latency: {result.latency_ms:.1f}ms):"
    )

    for name, data in segmentation.concepts.items():
        color = COLORS.get(name.lower(), COLORS["default"])
        print(f"  {name}: {data.count} found")

        for detection in data.instances:
            x1, y1, x2, y2 = map(int, detection.box)
            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)

            if detection.mask is not None:
                mask_np = np.array(detection.mask, dtype=np.uint8)
                contours, _ = cv2.findContours(
                    mask_np, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                cv2.drawContours(canvas, contours, -1, color, 2)

            label = f"{name} {detection.score:.2f}"
            (w, h), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
            cv2.rectangle(canvas, (x1, y1 - h - 5), (x1 + w, y1), color, -1)
            cv2.putText(
                canvas,
                label,
                (x1, y1 - 5),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (255, 255, 255),
                1,
            )

    if not cv2.imwrite(str(output_path), canvas):
        raise OSError(f"Could not write result image: {output_path}")
    print(f"[{model_name}] Image saved to: {output_path}")


async def main() -> None:
    """Run Inference for both Grounded SAM and OwlV2."""
    IMAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not IMAGE_PATH.exists():
        print(f"Please place an image file at {IMAGE_PATH} before running.")
        return

    image_bgr = cv2.imread(str(IMAGE_PATH))
    if image_bgr is None:
        print(f"Could not read the image at {IMAGE_PATH}.")
        return
    image_rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    concepts_to_find = "soldier. tent. satellite dish"

    loader = HuggingFaceMockLoader()
    engine = InferenceEngine(loader=loader)
    print(f"\nDetecting '{concepts_to_find}'...")

    await engine.load_model("grounded_sam")
    request_dino = PredictionRequest(
        model_name="grounded_sam",
        features={
            "image": image_rgb,
            "text": concepts_to_find,
            "threshold": 0.3,
            "use_tiling": True,
            "tile_size": 640,
            "tile_overlap": 0.25,
            "nms_threshold": 0.25,
            "return_masks": False,
        },
    )
    result_dino = engine.predict(request_dino)
    draw_and_save_predictions(
        image_bgr, result_dino, OUTPUT_PATH_DINO, "Grounded SAM"
    )
    engine.unload_model("grounded_sam")

    await engine.load_model("owlv2")
    request_owl = PredictionRequest(
        model_name="owlv2",
        features={
            "image": image_rgb,
            "text": concepts_to_find,
            "threshold": 0.2,
        },
    )
    result_owl = engine.predict(request_owl)
    draw_and_save_predictions(image_bgr, result_owl, OUTPUT_PATH_OWL, "OwlV2")
    engine.unload_model("owlv2")


if __name__ == "__main__":
    asyncio.run(main())
