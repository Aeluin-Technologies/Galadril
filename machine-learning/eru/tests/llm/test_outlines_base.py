"""Tests for base Outlines structured generation core class logic."""

from __future__ import annotations

import pytest
from eru.common.exceptions import ReasoningError
from eru.llm.outlines_base import OutlinesGenerator
from pydantic import BaseModel


class SamplePayload(BaseModel):
    active: bool


def test_generate_handles_pydantic_instance_passthrough() -> None:
    """Verifies structural extraction returns direct model fields intact."""

    def model_returning_instance(*args: object, **kwargs: object):
        return SamplePayload(active=True)

    generator = OutlinesGenerator(model=model_returning_instance)
    result = generator.generate("prompt", SamplePayload)
    assert result.active is True


def test_generate_raises_reasoning_error_on_validation_failure() -> None:
    """Ensures unexpected payload schemas raise explicit reasoning errors."""

    def model_returning_invalid(*args: object, **kwargs: object):
        return {"active": "not-a-boolean"}

    generator = OutlinesGenerator(model=model_returning_invalid)
    with pytest.raises(ReasoningError):
        generator.generate("prompt", SamplePayload)


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
