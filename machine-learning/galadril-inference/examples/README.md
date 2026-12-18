## Galadril-inference examples.

These examples are not layered. Each one illustrates the use of a single model.

## Adaptive multiresolution inference

Run the [range detector](multiresolution.py) from the repository root with
the authenticated BuildBuddy configuration. The example uses the public
partition SDK and six synthetic readings. It needs no model download.

```sh
bazel test --config=ci --config=ci-push --test_output=all \
  //machine-learning/galadril-inference/examples:multiresolution_test
```

The detector keeps the median estimator and changes its refinement rule.
A range of at least five triggers splitting. The quiet site stays whole.
The variable site splits into four overlapping windows of sizes 1, 2, 2
and 1. The root median uses the six original readings exactly once.
Expect `median 4.0 reused 7` followed by the replay fingerprint. The
example checks both JSON restoration and in-memory reuse.

The range is sensitive to outliers and the threshold is illustrative.
Overlapping windows share observations and cannot be treated as independent
replications. Both replays use the same local inputs. A service must
authenticate the report and reauthorize the snapshot before reuse.

## Runtime installation

Install only the backends required by the deployment. ONNX is the default for
embeddings, object detection, face recognition, time-series forecasting, and
audio diarization:

```bash
# Portable CPU deployment.
uv sync --extra onnx-cpu --extra embeddings --extra vision

# NVIDIA GPU deployment (do not install the CPU ONNX extra as well).
uv sync --extra onnx-gpu --extra embeddings --extra vision
```

ONNX execution providers are selected automatically in accelerator-first order.
Set `GALADRIL_DEVICE=cpu`, `cuda`, `rocm`, `directml`, `coreml`, or `openvino`
to pin a backend. `GALADRIL_ONNX_INTRA_OP_THREADS` and
`GALADRIL_ONNX_INTER_OP_THREADS` cap ONNX worker threads for latency-sensitive
services. Install `legacy-torch` only for models that do not yet have a
reliable ONNX equivalent, such as GLM-OCR and GeoCLIP.

## Discovery with a custom detector

Run `bazel test --config=remote //machine-learning/galadril-inference/examples:discovery_test --test_output=all`.
Eight independent synthetic units give event rates of 3/4 and 1/4. The detector
compares each group with the other four units. Only the +0.5 contrast reaches
the directional threshold. The two comparisons share observations and provide
descriptive scores, without a significance or causal interpretation.

## object traces

Run `bazel test --config=remote //machine-learning/galadril-inference/examples:object_traces_test --test_output=all`.
Three synthetic events cost 30 cents in total. Both objects open and close
together. Only one undergoes review, so the other has a direct open-to-close
edge. Times are exact, non-overlapping milliseconds. These observed transitions
do not establish causality or whether review was required.
