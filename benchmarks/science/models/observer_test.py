"""Model SDK contracts for the measurement projection."""

import json
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase, main

from galadril_inference.common.exceptions import ModelLoadError
from galadril_inference.common.types import PredictionRequest
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.storage.local import LocalLoader

from science.models.observer import MachineObserver, RiverObserver


def _request(name: str, **fields: object) -> PredictionRequest:
    row = {"index": 2, "timestamp": "0.001", **fields}
    return PredictionRequest(
        model_name=name, features={"data": json.dumps(row)}
    )


class EngineTest(IsolatedAsyncioTestCase):
    async def test_sdk_bootstrap_and_cached_load(self) -> None:
        with TemporaryDirectory() as directory:
            engine = InferenceEngine(loader=LocalLoader(directory))
            for name in ("science_machine", "science_river"):
                for _ in range(2):
                    await engine.load_model(name)
                    result = engine.predict(_request(name, x0="1.25"))
                    self.assertEqual(result.model_name, name)
                    self.assertEqual(
                        result.prediction["scalar_evidence"], {"x0": 1.25}
                    )
                    engine.unload_model(name)


class ObserverTest(TestCase):
    def _loaded(self, model: MachineObserver | RiverObserver) -> None:
        directory = self.enterContext(TemporaryDirectory())
        model.download(directory)
        model.load(directory)

    def test_measurement_proposal_encodes_u64_as_exact_decimal_text(
        self,
    ) -> None:
        for model in (MachineObserver(), RiverObserver()):
            self._loaded(model)
            for index in (0, 42, 2**53 + 1, 2**64 - 1):
                output = model.predict(
                    _request(model.meta().name, index=index, x1="1")
                )
                self.assertEqual(
                    output.prediction["gol_event_value"],
                    {
                        "kind": "measurement",
                        "coordinate": "0.001",
                        "sample_index": str(index),
                    },
                )
            for invalid in (-1, 2**64, "42", True):
                with self.assertRaises(ValueError):
                    model.predict(
                        _request(model.meta().name, index=invalid, x1="1")
                    )

    def test_artifact_binds_ontology(self) -> None:
        with TemporaryDirectory() as directory:
            MachineObserver().download(directory)
            with self.assertRaises(ModelLoadError):
                RiverObserver().load(directory)

    def test_scoped_projection(self) -> None:
        for model in (MachineObserver(), RiverObserver()):
            name = model.meta().name
            request = _request(name, x0="0", x1="", x2="1.25")
            with self.assertRaises(RuntimeError):
                model.predict(request)
            self._loaded(model)
            output = model.predict(request)
            self.assertEqual(output.request_id, request.request_id)
            self.assertEqual(
                output.prediction["scalar_evidence"], {"x0": 0.0, "x2": 1.25}
            )
            self.assertEqual(
                output.prediction["gol_symbol_key"], model.owner + "::Subject"
            )
            model.cleanup()
            with self.assertRaises(RuntimeError):
                model.predict(request)

    def test_duplicate_fields_are_ambiguous(self) -> None:
        model = MachineObserver()
        self._loaded(model)
        for extra in ('"index":3', '"timestamp":"0"', '"x0":"6"'):
            payload = '{"index":2,"timestamp":"now","x0":"5",' + extra + "}"
            request = PredictionRequest(
                model_name=model.meta().name, features={"data": payload}
            )
            with self.assertRaises(ValueError):
                model.predict(request)

    def test_omissions_and_failures(self) -> None:
        model = MachineObserver()
        self._loaded(model)
        name = model.meta().name
        for bad in (
            {"x0": "NaN"},
            {"x0": "inf"},
            {"x0": "1e450"},
            {"x0": ""},
            {"truth": "2"},
            {"x96": "3"},
            {"x1": 1},
            {f"x{i}": "1" for i in range(17)},
        ):
            with self.assertRaises(ValueError):
                model.predict(_request(name, **bad))
        with self.assertRaises(ValueError):
            model.predict(_request("other", x0="10"))
        category = model.predict(_request(name, x4="MAIN_CH1_MPF|0"))
        self.assertNotIn("scalar_evidence", category.prediction)


if __name__ == "__main__":
    main()
