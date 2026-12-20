"""Authenticated model execution for trusted workloads."""

from .transport import ModelClient, ModelFailure, ModelResponse

__all__ = ["ModelClient", "ModelFailure", "ModelResponse"]
