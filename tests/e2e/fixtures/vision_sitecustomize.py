"""Register only the models supplied to this isolated Vision test."""

import os

from e2e_inference_model import E2EDeterministicModel as E2EDeterministicModel

if os.getenv("GALADRIL_E2E_VISION_SIGLIP") == "1":
    from vision_kafka_siglip2 import E2ESigLIP2Model as E2ESigLIP2Model
