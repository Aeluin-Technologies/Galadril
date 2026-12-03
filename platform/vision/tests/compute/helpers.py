"""Unit tests evaluating shared data serialization and array mapping helpers."""

from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from galadril_vision.compute.helpers import (
    build_raw_data_record,
    build_state_value,
    decode_raw_content,
    document_evidence,
    extract_embedding_items,
    extract_inline_text,
    infer_raw_modality,
    is_tenant_raw_key,
    pad_embedding_if_needed,
    resolve_raw_storage_location,
    vector_dimensions,
    vector_search_timeout_seconds,
)


def test_document_evidence_requires_explicit_immutable_source_binding() -> None:
    payload = {
        "document_evidence": {"source_id": "a" * 32, "checksum": "b" * 64}
    }
    assert document_evidence(payload) == [payload["document_evidence"]]
    assert document_evidence(
        {"document_evidence": [payload["document_evidence"]]}
    ) == [payload["document_evidence"]]
    assert document_evidence({}) is None
    for invalid in (
        {"source_id": "../other", "checksum": "b" * 64},
        {"source_id": "a" * 32},
        {"source_id": "a" * 32, "checksum": "b" * 64, "tenant": "other"},
        [],
        [payload["document_evidence"]] * 17,
    ):
        with pytest.raises(ValueError, match="document evidence"):
            document_evidence({"document_evidence": invalid})


def test_document_evidence_deduplicates_bindings_in_source_order() -> None:
    first = {"source_id": "a" * 32, "checksum": "b" * 64}
    second = {"source_id": "a" * 32, "checksum": "c" * 64}
    third = {"source_id": "b" * 32, "checksum": "c" * 64}

    assert document_evidence(
        {"document_evidence": [first, second, first, third]}
    ) == [
        first,
        second,
        third,
    ]


@pytest.mark.parametrize(
    ("field", "invalid"),
    (
        ("source_id", 42),
        ("source_id", "a" * 31 + "g"),
        ("source_id", "A" * 32),
        ("checksum", None),
        ("checksum", "b" * 63),
        ("checksum", "b" * 63 + "\n"),
        ("checksum", "B" * 64),
    ),
)
def test_document_evidence_rejects_noncanonical_identifiers(
    field: str, invalid: object
) -> None:
    binding: dict[str, object] = {"source_id": "a" * 32, "checksum": "b" * 64}
    binding[field] = invalid

    with pytest.raises(
        ValueError, match="Invalid document evidence identifier"
    ):
        document_evidence({"document_evidence": binding})


class TestHelpersModule:
    """Validates structural array mappings, extractions, and conversions."""

    def test_pad_embedding_if_needed(self) -> None:
        """Tests dimension scaling, alignment adjustments, and input size constraints."""
        assert pad_embedding_if_needed(None) is None

        exact = [1.0] * 1024
        assert pad_embedding_if_needed(exact) == exact

        short = [1.0, 2.0]
        padded = pad_embedding_if_needed(short, expected_dim=5)
        assert padded == [1.0, 2.0, 0.0, 0.0, 0.0]

        long = [1.0] * 10
        with pytest.raises(
            ValueError,
            match="Embedding dimension 10 exceeds maximum allowed limit",
        ):
            pad_embedding_if_needed(long, expected_dim=5)

    @pytest.mark.parametrize(
        "vector",
        [
            [float("nan"), 1.0],
            [float("inf"), 1.0],
            np.asarray([[-float("inf"), 1.0]], dtype=np.float64),
            [1.0, 1e100],
        ],
    )
    def test_padding_rejects_nonfinite_float32_embeddings(
        self, vector: object
    ) -> None:
        """Only finite values may reach vector search or persistence."""
        with pytest.raises(ValueError, match="finite float32"):
            pad_embedding_if_needed(vector, expected_dim=2)

    def test_padding_flattens_array_rows_in_order(self) -> None:
        """Aligned model tensors retain the component order used by search."""
        vector = np.asarray([[1.0, 2.0], [3.0, 4.0]], dtype=np.float32)

        assert pad_embedding_if_needed(vector, expected_dim=5) == [
            1.0,
            2.0,
            3.0,
            4.0,
            0.0,
        ]

    def test_padding_converts_numeric_text_arrays(self) -> None:
        """NumPy's text dtype still accepts lossless numeric representations."""
        vector = np.asarray(["0.5", "1.25"], dtype=np.dtypes.StringDType())

        assert pad_embedding_if_needed(vector, expected_dim=2) == [0.5, 1.25]

    def test_padding_rejects_oversized_array_before_dtype_conversion(
        self,
    ) -> None:
        """A rejected tensor must not allocate a destination float32 buffer."""
        vector = np.zeros((2, 2048), dtype=np.float64)

        with (
            patch.object(np, "asarray", wraps=np.asarray) as convert,
            pytest.raises(
                ValueError,
                match="Embedding dimension 4096 exceeds maximum allowed limit",
            ),
        ):
            pad_embedding_if_needed(vector, expected_dim=1024)

        convert.assert_not_called()

    @pytest.mark.parametrize("size", [1, 128, 512, 1024, 4096])
    @pytest.mark.parametrize("padding", [0, 17])
    def test_padding_preserves_components_and_is_idempotent(
        self, size: int, padding: int
    ) -> None:
        """List and strided tensor representations yield the same aligned vector."""
        values = [(index % 127 - 64) / 8 for index in range(size)]
        interleaved = np.empty((size, 2), dtype=np.float32)
        interleaved[:, 0] = values
        interleaved[:, 1] = -100.0
        expected_dimension = size + padding

        for representation in (values, interleaved[:, :1]):
            aligned = pad_embedding_if_needed(
                representation, expected_dim=expected_dimension
            )

            assert aligned is not None
            assert len(aligned) == expected_dimension
            assert aligned[:size] == values
            assert aligned[size:] == [0.0] * padding
            assert (
                pad_embedding_if_needed(
                    aligned, expected_dim=expected_dimension
                )
                == aligned
            )

    def test_get_vector_dimensions(self) -> None:
        """Validates fallback mechanisms when configuration metadata fields are invalid."""
        mock_config = MagicMock()
        mock_config.vector_dimensions = 512
        assert vector_dimensions(mock_config) == 512

        mock_config.vector_dimensions = "invalid_int"
        assert vector_dimensions(mock_config) == 1024

    def test_get_vector_search_timeout_s(self) -> None:
        """Validates conversions from milliseconds config attributes to seconds."""
        mock_config = MagicMock()
        mock_config.vector_search_timeout_ms = 3000
        assert vector_search_timeout_seconds(mock_config) == 3.0

        mock_config.vector_search_timeout_ms = "string_fail"
        assert vector_search_timeout_seconds(mock_config) == 5.0

    def test_normalize_model_key(self) -> None:
        """Ensures file paths, empty strings, and model definitions reduce to tokens."""
        for value, expected in (
            (None, "default"),
            ("   ", "default"),
            ("path/to/model.onnx", "model"),
            ("simple_model", "simple_model"),
        ):
            (item,) = extract_embedding_items(
                {"embedding": [0.1], "model_name": value}, "default"
            )
            assert item["model_name"] == expected

    def test_infer_modality(self) -> None:
        """Tests deduction mappings based on file suffix types or payload details."""
        meta = {"modality": "  VIDEO  "}
        assert infer_raw_modality("", {}, meta) == "video"
        assert (
            infer_raw_modality("file.png", {"modality": "audio"}, meta)
            == "video"
        )
        assert (
            infer_raw_modality("file.png", {"input_type": "audio"}, None)
            == "audio"
        )
        assert (
            infer_raw_modality("file.PNG", None, {"modality": " "}) == "image"
        )

        meta_mime = {"mime_type": "image/jpeg"}
        assert infer_raw_modality("", {}, meta_mime) == "image"

        assert infer_raw_modality("file.png", {}, {}) == "image"
        assert infer_raw_modality("file.mp3", {}, {}) == "audio"
        assert infer_raw_modality("file.mp4", {}, {}) == "video"
        assert infer_raw_modality("file.txt", {}, {}) == "text"
        assert infer_raw_modality("file.pdf", {}, {}) == "document"
        assert (
            infer_raw_modality("unknown.xyz", {}, {}, default="fallback")
            == "fallback"
        )

    def test_extract_text_payload(self) -> None:
        """Verifies text field discoveries across unstructured payload blocks."""
        assert extract_inline_text(None) is None
        assert (
            extract_inline_text({"body": "extracted text"}) == "extracted text"
        )
        assert extract_inline_text({"irrelevant": "val"}) is None

    def test_storage_location(self) -> None:
        """Validates explicit parsing rules for S3 resource paths."""
        assert resolve_raw_storage_location(
            "s3://my-bucket/my-key/path", "b", "p"
        ) == (
            "my-bucket",
            "my-key/path",
        )
        assert resolve_raw_storage_location("s3://bucket-only", "b", "p") == (
            "bucket-only",
            "",
        )
        assert resolve_raw_storage_location("relative/path", "b", "p") == (
            "b",
            "p/relative/path",
        )
        assert resolve_raw_storage_location("tenant/raw/file", "b", "") == (
            "b",
            "tenant/raw/file",
        )

    def test_tenant_raw_key_requires_tenant_first_layout(self) -> None:
        assert is_tenant_raw_key("tenant_a/raw/camera/frame.jpg", "tenant_a")
        assert not is_tenant_raw_key(
            "raw/tenant_a/camera/frame.jpg", "tenant_a"
        )
        assert not is_tenant_raw_key(
            "tenant_b/raw/camera/frame.jpg", "tenant_a"
        )
        assert not is_tenant_raw_key("tenant_a/camera/frame.jpg", "tenant_a")

    @pytest.mark.parametrize(
        "key",
        [
            "/tenant_a/raw/sample.txt",
            "tenant_a//raw/sample.txt",
            "tenant_a/raw//sample.txt",
            "tenant_a/raw/sample.txt/",
        ],
    )
    def test_tenant_raw_key_requires_exact_object_path(self, key: str) -> None:
        """Require the original key to use canonical segment boundaries."""
        assert not is_tenant_raw_key(key, "tenant_a")

    def test_decode_raw_content(self) -> None:
        """Evaluates content reconstruction across media modalities."""
        content = b"fake_bytes"
        with (
            patch(
                "galadril_vision.compute.helpers.cv2.imdecode",
                return_value="decoded_cv2",
            ),
            patch("galadril_vision.compute.helpers.np.frombuffer"),
        ):
            assert (
                decode_raw_content(content, "image", None, "id")
                == "decoded_cv2"
            )

        with (
            patch(
                "galadril_vision.compute.helpers.cv2.imdecode",
                return_value=None,
            ),
            patch("galadril_vision.compute.helpers.np.frombuffer"),
        ):
            assert decode_raw_content(content, "image", None, "id") is None

        text_content = b"hello"
        assert decode_raw_content(text_content, "text", None, "id") == "hello"
        assert decode_raw_content(content, "binary", None, "id") == content

    def test_build_raw_data_record(self) -> None:
        """Validates schema structure constraints for generated record envelopes."""
        rec = build_raw_data_record(
            record_id="1",
            storage_path="s",
            raw_payload=None,
            metadata=None,
            content="c",
            modality="m",
            mime_type="mt",
        )
        assert rec["record_id"] == "1"
        assert rec["raw_payload"] == {}
        assert rec["metadata"] == {}

    def test_is_numeric_embedding(self) -> None:
        """Validates data type checks for numerical vector representations."""
        for vector in (np.array([1, 2]), [1, 2.5]):
            (item,) = extract_embedding_items({"embedding": vector}, "fixture")
            assert item["embedding"] is vector

        assert extract_embedding_items({"embedding": []}, "fixture") == []
        assert (
            extract_embedding_items({"embedding": ["not_a_number"]}, "fixture")
            == []
        )

    def test_extract_embedding_items(self) -> None:
        """Validates extraction traversals through nested dictionnary objects."""
        assert extract_embedding_items("not_a_dict", "m") == []

        faces_pred = {"faces": [{"embedding": [0.1], "confidence": 0.9}]}
        res = extract_embedding_items(faces_pred, "model/name.onnx")
        assert len(res) == 1
        assert res[0]["model_name"] == "name"

        nested_pred = {
            "embedding": [0.2],
            "embeddings": [[0.3]],
            "child": {"vector": [0.4], "embeddings": "not_list"},
        }
        res_nested = extract_embedding_items(nested_pred, "m")
        assert len(res_nested) >= 3

    def test_build_state_value(self) -> None:
        """Ensures dictionary metrics translate accurately to system states."""
        item: dict[str, object] = {
            "confidence": 0.8,
            "bbox": [1, 2],
            "metadata": {"meta": "data"},
        }
        sv = build_state_value(
            item, modality="m", model_name="mn", event_id="evt"
        )
        assert sv["modality"] == "m"
        assert sv["confidence"] == 0.8
        assert sv["metadata"] == {"meta": "data"}

    def test_scalar_evidence_survives_inference_and_state_projection(
        self,
    ) -> None:
        """Randomized assignment and outcome must survive the Vision sink."""
        prediction = {
            "embedding": [0.25, 0.5],
            "scalar_evidence": {"treatment": 1.0, "outcome": 6.5},
        }
        items = extract_embedding_items(prediction, "e2e_deterministic")
        assert len(items) == 1
        state = build_state_value(
            items[0], modality="e2e", model_name="e2e", event_id="evt_trial"
        )
        assert state["scalar_evidence"] == {"treatment": 1.0, "outcome": 6.5}

    def test_integer_scalar_evidence_preserves_source_row_precision(
        self,
    ) -> None:
        """Row identifiers must not be rounded through binary floats."""
        source_row = 2**53 + 1
        state = build_state_value(
            {"scalar_evidence": {"source_row": source_row, "score": 0.5}},
            modality="e2e",
            model_name="e2e",
            event_id="evt_retail",
        )

        assert state["scalar_evidence"] == {
            "source_row": source_row,
            "score": 0.5,
        }


def test_state_projection_keeps_only_supported_numeric_evidence() -> None:
    state = build_state_value(
        {
            "spatial": {
                "latitude": 51,
                "longitude": -0.5,
                "accuracy_meters": 4,
            },
            "scalar_evidence": {
                "accepted_score": 0.75,
                42: 2,
                "": 1,
                "x" * 65: 3,
                "bad name": 4,
                "boolean": True,
                "string": "5",
                "non_finite": float("inf"),
            },
        },
        modality="image",
        model_name="face",
        event_id="event",
    )

    assert state == {
        "modality": "image",
        "model_name": "face",
        "event_id": "event",
        "lat": 51.0,
        "lon": -0.5,
        "accuracy_meters": 4.0,
        "scalar_evidence": {"accepted_score": 0.75},
    }


@pytest.mark.parametrize(
    "scalar_evidence",
    [
        {},
        {"invalid": False},
        {f"measurement_{index}": index for index in range(17)},
    ],
)
def test_state_projection_omits_incomplete_spatial_and_scalar_evidence(
    scalar_evidence: dict[str, object],
) -> None:
    state = build_state_value(
        {
            "spatial": {"latitude": 51, "accuracy_meters": "unknown"},
            "scalar_evidence": scalar_evidence,
            "metadata": {},
        },
        modality="image",
        model_name="face",
        event_id="event",
    )

    assert state == {
        "modality": "image",
        "model_name": "face",
        "event_id": "event",
    }


@pytest.mark.parametrize("latitude", [True, float("nan"), float("inf"), 91])
def test_state_projection_preserves_valid_accuracy_without_invalid_coordinates(
    latitude: object,
) -> None:
    state = build_state_value(
        {
            "spatial": {
                "latitude": latitude,
                "longitude": 180,
                "accuracy_meters": 2,
            }
        },
        modality="image",
        model_name="face",
        event_id="event",
    )

    assert state == {
        "modality": "image",
        "model_name": "face",
        "event_id": "event",
        "accuracy_meters": 2.0,
    }


@pytest.mark.parametrize("accuracy", [False, -1, float("inf"), 10**400])
def test_state_projection_preserves_valid_coordinates_without_invalid_accuracy(
    accuracy: object,
) -> None:
    state = build_state_value(
        {
            "spatial": {
                "latitude": -90,
                "longitude": 180,
                "accuracy_meters": accuracy,
            }
        },
        modality="image",
        model_name="face",
        event_id="event",
    )

    assert state == {
        "modality": "image",
        "model_name": "face",
        "event_id": "event",
        "lat": -90.0,
        "lon": 180.0,
    }


def test_extraction_preserves_explicit_gol_business_values() -> None:
    prediction = {
        "embedding": [0.1, 0.2],
        "gol_symbol_key": "e2e.lifecycle::E2EEntity",
        "gol_value": {"label": "sample", "confidence": 0.9},
    }
    items = extract_embedding_items(prediction, "fixture")
    assert items[0]["gol_symbol_key"] == prediction["gol_symbol_key"]
    assert items[0]["gol_value"] == prediction["gol_value"]


def test_face_extraction_keeps_the_prediction_replayable() -> None:
    vector = [0.1, 0.2]
    face: dict[str, object] = {"embedding": vector, "confidence": 0.9}
    prediction = {"faces": [face]}

    items = extract_embedding_items(prediction, "model/name.onnx")
    items[0]["resolution_action"] = "linked"

    assert items[0]["model_name"] == "name"
    assert items[0]["embedding"] is vector
    assert face == {"embedding": vector, "confidence": 0.9}


def test_embedding_keys_keep_the_order_used_for_observation_identity() -> None:
    prediction = {
        "vector": [0.4],
        "features": [0.5],
        "embeddings": [[0.2], [0.3]],
        "embedding": [0.1],
        "child": {"embedding": [0.6]},
    }

    items = extract_embedding_items(prediction, "model/name.onnx")

    assert [entry["embedding"] for entry in items] == [
        [0.1],
        [0.2],
        [0.3],
        [0.4],
        [0.5],
        [0.6],
    ]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
