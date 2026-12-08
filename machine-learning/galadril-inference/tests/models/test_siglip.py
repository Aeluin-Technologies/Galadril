"""Exercise SigLIP resource ownership with the ONNX adapter boundary stubbed."""

import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Self

import numpy as np
import pytest
from galadril_inference.common.exceptions import ModelLoadError
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.embedding import siglip
from galadril_inference.models.embedding.siglip import SigLIPModel
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class _Tensor:
    name: str
    shape: tuple[str, int] | None = None


class _Session:
    def get_inputs(self) -> list[_Tensor]:
        return [_Tensor("input_ids", ("batch", 2))]

    def get_outputs(self) -> list[_Tensor]:
        return [_Tensor("text_embeds")]

    def get_providers(self) -> list[str]:
        return ["CPUExecutionProvider"]

    def run(
        self, outputs: None, feeds: dict[str, NDArray[np.int64]]
    ) -> list[NDArray[np.float32]]:
        assert outputs is None
        assert tuple(feeds) == ("input_ids",)
        np.testing.assert_array_equal(feeds["input_ids"], [[1, 2]])
        return [np.array([[3.0, 4.0]], dtype=np.float32)]


class _Processor:
    @classmethod
    def from_pretrained(cls, path: str, *, local_files_only: bool) -> Self:
        assert Path(path).is_dir()
        assert local_files_only
        return cls()

    def __call__(
        self,
        *,
        text: list[str],
        padding: str,
        max_length: int,
        truncation: bool,
        return_tensors: str,
    ) -> dict[str, NDArray[np.int64]]:
        assert text == ["fixture"]
        assert padding == "max_length"
        assert max_length == 2
        assert truncation
        assert return_tensors == "np"
        return {"input_ids": np.array([[1, 2]], dtype=np.int64)}


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "onnx"
    folder.mkdir()
    (folder / "vision_model_int8.onnx").touch()
    (folder / "text_model_int8.onnx").touch()
    transformers = ModuleType("transformers")
    vars(transformers)["AutoProcessor"] = _Processor
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    return tmp_path


def test_reload_failure_preserves_the_ready_model(
    artifacts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[tuple[str, str]] = []

    def create_session(path: Path, *, device: str) -> _Session:
        opened.append((path.name, device))
        if device == "cuda" and path.name == "text_model_int8.onnx":
            raise RuntimeError("fixture accelerator unavailable")
        return _Session()

    monkeypatch.setattr(siglip, "create_session", create_session)
    model = SigLIPModel()
    request = PredictionRequest(
        model_name="siglip2",
        features={"action": "embed_text", "text": "fixture"},
    )
    model.load(str(artifacts), device="cpu")
    assert model.predict(request).confidence == 1.0

    with pytest.raises(ModelLoadError):
        model.load(str(artifacts), device="cuda")

    assert model.predict(request).confidence == 1.0
    assert opened == [
        ("vision_model_int8.onnx", "cpu"),
        ("text_model_int8.onnx", "cpu"),
        ("vision_model_int8.onnx", "cuda"),
        ("text_model_int8.onnx", "cuda"),
    ]
    model.cleanup()
    with pytest.raises(ModelLoadError, match="not loaded"):
        model.predict(request)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
