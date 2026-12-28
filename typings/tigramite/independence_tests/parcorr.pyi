"""Analytic ParCorr configuration used with Tigramite 5.2.10.1."""

from typing import Literal

class ParCorr:
    def __init__(self, *, significance: Literal["analytic"]) -> None: ...
