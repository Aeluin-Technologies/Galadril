# Matched trained features and ordinal ranking

The controller admits a single history and a single authority before starting a
fresh process. The worker must first fail to open the existing source, grader
and sibling files with a permissions error. Missing files fail the attempt.
The external supervisor also pins the executable, Python modules, native
libraries, model, input ordering and selected profile.

The CPU run uses the repository's Qwen3EmbeddingModel pooled path and the
existing Scribe rank fusion. The model revision, SHA-256, retrieval instruction,
dimension and runtime version are constants in encoder.py. No downloader runs
inside the worker. Use the full 1,024-dimensional unit vectors, cosine scan and
chronological ordinal ties. Hybrid search consumes BM25 hits in their original
order, plus the exhaustive dense permutation. Each is one equal-weight RRF
channel with one-based ranks and offset 60. The 256-unit ceiling applies to
both arms. Refuse an oversized treatment without shortening the history.

## Private packets

Use the typed functions in worker.py and rank_worker.py to generate and parse
canonical UTF-8 lines with exactly one LF. The supervisor removes the LF when
reading, so restore it before decoding. Binary vectors use canonical base64
of 1,024 little-endian binary64 values. The response is private to the
authorized controller. Never persist raw vectors, text or queries in reports.

* worker.py receives the model directory after the three denial controls.
  Its pre-query output contains unit vectors, optional auxiliary vectors,
  character counts for unaugmented context prefixes, a profile digest and
  cumulative usage. Only after SEALED may the controller send a query and EOF.
  A terminal REFUSED line contains the last admitted cumulative usage for a
  known token limit. Unexpected failures and malformed inputs have no valid
  response. The controller must treat missing accounting as incomplete.
* For matched lexical evaluation, pass --tokenizer after the model directory
  with no auxiliary inputs. A vocabulary-only context counts document and
  templated query tokens as probes and computes original prefix lengths.
  It never constructs the trained embedding context. A failure in document
  inference cannot change the lexical result.
* For matched graph evaluation, keep the common document packet free of
  graph-specific rows. Pass --extras to a separate process with only the
  official arm's auxiliary texts. After SEALED, send the constant FINISH line
  and EOF. It accepts no query and reports only auxiliary vectors and costs.
  Complete that exchange in the ingestion budget of its sole consumer.
* rank_worker.py receives dense or hybrid after the three controls. It gets
  only the document matrix before SEALED, then the query vector with lexical
  ordinals for hybrid and EOF. It returns an exhaustive ordinal permutation.
  The supervisor must withhold every other field and deny the model directory.
* Debit document and auxiliary or query inference separately. The vocabulary
  check and Qwen's pooled preflight each perform a tokenizer probe, in addition
  to native embedding. Prefix tokenization omits BOS and charges both the
  original tokenization and any retained-prefix retokenization. The controller
  combines auxiliary, probes, prefix and query on one auxiliary ledger.
  Charge shared features in full per authorized consumer.

## Apple Silicon CPU build

The repository lock pins llama-cpp-python 0.3.36. Its Apple CMake configuration
forces Metal on even with GGML_METAL=OFF. The stock wheel tried to create a
Metal command queue in the CPU run with zero offloaded layers. That failed
under confinement. Keep the system libraries and the project environment
unchanged. Use the following in a fresh private directory containing the
sdist from uv.lock and an absolute PYTHON path to the study interpreter.
The include runs when the vendor llama.cpp project starts, after the outer
Apple overrides. A fresh uv cache is essential because a previous wheel may
otherwise be reused.

```sh
set -eu
umask 077
echo '832db0699007f1be95a7e41ef12e88926b02ba836461e36a36372db2760c1a2e  llama_cpp_python-0.3.36.tar.gz' | shasum -a 256 -c -
cat > cpu.cmake <<'CMAKE'
set(GGML_METAL OFF CACHE BOOL "Disable Metal for isolated CPU evaluation" FORCE)
set(GGML_METAL_EMBED_LIBRARY OFF CACHE BOOL "No Metal shader" FORCE)
CMAKE
export CMAKE_ARGS="-DCMAKE_PROJECT_llama.cpp_INCLUDE=$PWD/cpu.cmake -DGGML_METAL=OFF -DGGML_BLAS=OFF -DGGML_ACCELERATE=OFF -DGGML_OPENMP=OFF"
export CMAKE_BUILD_PARALLEL_LEVEL=3
export UV_CACHE_DIR="$PWD/cache-pure"
uv pip install --reinstall --no-deps --python "$PYTHON" --target "$PWD/site-pure" "$PWD/llama_cpp_python-0.3.36.tar.gz"
shasum -a 256 site-pure/llama_cpp/lib/*.dylib
```

The measured build used uv 0.13.10, CPython 3.13.15, Apple clang 21.0.0,
CMake 4.5.1, Ninja 1.13.2, scikit-build-core 1.2.1, packaging 26.4 and
pathspec 1.1.1. Put the dedicated site-pure first in the isolated import path.
Verify llama_supports_gpu_offload() returns false, require no Metal dylib,
and bind the actual library hashes separately from the semantic profile.
Rebuilding may change hashes and requires a new validation before use.

| Measured CPU artifact | SHA-256 |
| --- | --- |
| libllama.dylib | 9db74438b11941a4e9d8a43b7335443322da027f20f08208eb385f7681c5a02c |
| libggml.dylib | 2f6bc32e066e9a6d0ad07fd00491fa18dcfc5e421f748d406693602c5f4f19bd |
| libggml-base.dylib | 618c429f0ed52753c9c127bfb43c3330b725f64d807f069d9c63aeaa688157e7 |
| libggml-cpu.dylib | 2527ae0a2291d75d2c949c4aa4a4275fc8371b8149d4c10c69c21d4b607c6a56 |
| libmtmd.dylib | 2b19bd00924011537b4902d3f2fd55d0f3e848eb14f80ad602719e77fbf5e184 |

## Synthetic preflight only

One isolated Apple M2 run used worker b2c06efe, supervisor 16796e815 and
meter c14675194. The CPU profile was
`75124c849ffdb6b0c4c56ddc05d28200193f4faf82b1d14c08df8400ad5bdeb3`.
The two documents and anchors were the string ` hello` repeated 512 and
1,024 times. The question was `where?`. There were no auxiliary texts.
The worker charged 1,538 document tokens and 5,187 auxiliary tokens
(3,118 probes, 2,048 prefix, 21 query). Ingestion including startup took
14.571 s and query plus teardown took 0.301 s. Total CPU was 27.318 s.
Observed peak RSS was 3,621,978,112 bytes, peak scratch 224 bytes and peak
threads four including controller and watchdog. The 1,774 samples had a
maximum gap of 18.7 ms. Shorter peaks may be missed. Both document vectors
matched the stock CPU path outside confinement with maximum absolute error
zero on this pair. Separate isolated synthetic ordinal checks produced the
expected tie order in both arms. These observations establish no corpus
throughput, quality, broad numerical equivalence or accelerator qualification.
