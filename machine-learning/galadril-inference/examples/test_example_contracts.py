"""Verify inference example output without loading model weights."""

from pathlib import Path

import numpy as np
import pytest
import segmentation
from galadril_inference.common.types import PredictionResult


@pytest.mark.parametrize(
    "entities",
    [
        {"Place": ["Boston"]},
        [{"type": "Place", "name": "Boston"}],
        [{"type": "Place", "text": "Boston"}],
    ],
)
def test_extraction_renders_current_and_legacy_results(
    entities: object, capsys: pytest.CaptureFixture[str]
) -> None:
    from relation_extraction import print_results

    print_results(
        "eru",
        {
            "entities": entities,
            "relations": [
                {"source": "a", "target": "b", "relation_type": "contains"},
                {
                    "source_id": "b",
                    "target_id": "c",
                    "relation_type": "adjacent",
                },
            ],
        },
        4.5,
    )

    output = capsys.readouterr().out
    assert "Place: Boston" in output
    assert "(a) --[contains]--> (b)" in output
    assert "(b) --[adjacent]--> (c)" in output


def _detection() -> PredictionResult:
    return PredictionResult(
        model_name="fixture",
        model_version="1",
        prediction={
            "total_objects": 1,
            "concepts": {
                "marker": {
                    "count": 1,
                    "instances": [
                        {
                            "box": [2, 18, 12, 26],
                            "score": 0.75,
                            "mask": [[0, 0, 0], [0, 1, 0], [0, 0, 0]],
                        }
                    ],
                }
            },
        },
    )


def test_segmentation_renders_to_a_copy(tmp_path: Path) -> None:
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    output = tmp_path / "detections.png"

    segmentation.draw_and_save_predictions(
        image, _detection(), output, "fixture"
    )

    assert output.is_file()
    assert not image.any()


def test_segmentation_reports_unsaved_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def reject_write(*_args: object) -> bool:
        return False

    monkeypatch.setattr(segmentation.cv2, "imwrite", reject_write)
    output = tmp_path / "detections.png"
    image = np.zeros((32, 32, 3), dtype=np.uint8)

    with pytest.raises(OSError, match="detections.png"):
        segmentation.draw_and_save_predictions(
            image, _detection(), output, "fixture"
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
