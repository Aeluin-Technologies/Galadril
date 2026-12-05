"""Estimate an image location using the local CPU GeoCLIP model."""

import asyncio
import math
import sys
from pathlib import Path
from typing import Annotated

from galadril_inference.common.exceptions import (
    GaladrilInferenceError,
    ModelLoadError,
)
from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.loading.loader import ArtifactLoader
from galadril_inference.models.base import BaseModel
from galadril_inference.models.osint.geoclip import GeoCLIPModel
from inference_lifecycle import run_example_prediction
from pydantic import BaseModel as BoundaryModel
from pydantic import ConfigDict, Field, FiniteFloat, ValidationError

EXAMPLES_DIR = Path(__file__).parent.resolve()
IMAGE_PATH = EXAMPLES_DIR / "images" / "geo.jpg"

NANTES_LAT = 47.2023
NANTES_LON = -1.5369
EARTH_RADIUS_KM = 6371.0
_MODEL_NAME = "geoclip"
_TOP_K = 3


class _Location(BoundaryModel):
    model_config = ConfigDict(strict=True)

    latitude: Annotated[FiniteFloat, Field(ge=-90, le=90)]
    longitude: Annotated[FiniteFloat, Field(ge=-180, le=180)]
    probability: Annotated[FiniteFloat, Field(ge=0, le=1)]


class _Locations(BoundaryModel):
    model_config = ConfigDict(strict=True)

    predictions: Annotated[
        list[_Location], Field(min_length=1, max_length=_TOP_K)
    ]


class LocalArtifactLoader(ArtifactLoader):
    async def resolve(self, model_name: str, version: str) -> str:
        return str(EXAMPLES_DIR / "artifacts")

    async def exists(self, model_name: str, version: str) -> bool:
        return model_name == _MODEL_NAME

    async def upload(
        self, model_name: str, version: str, local_path: str
    ) -> None:
        raise ValueError("This example loader only resolves GeoCLIP artifacts.")


def haversine_distance(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> float:
    """Return the great-circle distance between two coordinate pairs."""
    p_lat1, p_lon1 = math.radians(lat1), math.radians(lon1)
    p_lat2, p_lon2 = math.radians(lat2), math.radians(lon2)

    dlat = p_lat2 - p_lat1
    dlon = p_lon2 - p_lon1

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(p_lat1) * math.cos(p_lat2) * math.sin(dlon / 2) ** 2
    )
    constrained = min(1.0, max(0.0, a))
    return (
        2
        * EARTH_RADIUS_KM
        * math.atan2(math.sqrt(constrained), math.sqrt(1.0 - constrained))
    )


def _load_geoclip_on_cpu(model: BaseModel, artifact_path: str) -> None:
    """Pin the example to CPU without widening the generic engine contract."""
    if not isinstance(model, GeoCLIPModel):
        raise ModelLoadError("geoclip", "The selected model is not GeoCLIP.")

    model.load(artifact_path, device="cpu")


def _print_locations(result: PredictionResult) -> None:
    try:
        locations = _Locations.model_validate(result.prediction).predictions
    except ValidationError:
        raise ValueError(
            "GeoCLIP returned invalid location candidates."
        ) from None

    print("--- Top GPS Predictions ---")
    for index, location in enumerate(locations, start=1):
        print(
            f"[{index}] Coordinates: ({location.latitude:.4f}, {location.longitude:.4f})"
            f" | Probability: {location.probability:.4f}"
        )

    best = locations[0]
    distance = haversine_distance(
        best.latitude, best.longitude, NANTES_LAT, NANTES_LON
    )
    print("\n--- Localization Verification ---")
    print(
        f"Target: Boulevard Paul Langevin, Nantes [{NANTES_LAT}, {NANTES_LON}]"
    )
    print(f"Prediction: [{best.latitude:.4f}, {best.longitude:.4f}]")
    print(f"Distance Error: {distance:.2f} km")


async def main() -> None:
    """Check that the demo image exists before allocating model resources."""
    if not await asyncio.to_thread(IMAGE_PATH.is_file):
        print(f"Error: Target image not found at {IMAGE_PATH}")
        return

    engine = InferenceEngine(loader=LocalArtifactLoader())
    request = PredictionRequest(
        model_name=_MODEL_NAME,
        features={
            "task": "image_to_gps",
            "image_path": str(IMAGE_PATH),
            "top_k": _TOP_K,
        },
    )
    _print_locations(
        await run_example_prediction(
            engine, request, initialize=_load_geoclip_on_cpu
        )
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, ValueError, RuntimeError, GaladrilInferenceError) as error:
        print(f"Geolocation example failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
