"""Fail if pipeline handlers are loaded during discovery."""

raise RuntimeError("Pipeline execution was not requested")
