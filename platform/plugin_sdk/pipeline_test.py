"""Public factory arguments must retain host identity and wire compatibility."""

import unittest

from galadril_pipeline.config import PipelineStep
from galadril_pipeline.events import PipelineCommand
from galadril_plugin_sdk.pipeline import PipelineCommand as PublicCommand
from galadril_plugin_sdk.pipeline import PipelineStep as PublicStep


class PipelineContractTest(unittest.TestCase):
    def test_handler_types_are_shared_with_host(self) -> None:
        self.assertIs(PublicCommand, PipelineCommand)
        self.assertIs(PublicStep, PipelineStep)


if __name__ == "__main__":
    unittest.main()
