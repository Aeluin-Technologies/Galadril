"""Register the fixture in every interpreter of the E2E scientific image."""

from e2e_inference_model import E2EDeterministicModel as E2EDeterministicModel
from science.models.observer import MachineObserver as MachineObserver
from science.models.observer import RiverObserver as RiverObserver
from vision_kafka_siglip2 import E2ESigLIP2Model as E2ESigLIP2Model
