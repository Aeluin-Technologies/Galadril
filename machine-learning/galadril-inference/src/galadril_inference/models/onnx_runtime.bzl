"""Selects the CUDA ONNX Runtime for the native Ray scientific image layer."""

_USE_ONNX_CUDA = str(Label(":use_onnx_cuda"))

def _onnx_runtime_impl(_ctx):
    return []

onnx_runtime_setting = rule(
    implementation = _onnx_runtime_impl,
    build_setting = config.bool(flag = False),
)

def _onnx_cuda_impl(_settings, _attrs):
    return {_USE_ONNX_CUDA: True}

_onnx_cuda = transition(
    implementation = _onnx_cuda_impl,
    inputs = [],
    outputs = [_USE_ONNX_CUDA],
)

def _onnx_cuda_layer_impl(ctx):
    return [DefaultInfo(files = depset(transitive = [
        src[DefaultInfo].files
        for src in ctx.attr.srcs
    ]))]

onnx_cuda_layer = rule(
    implementation = _onnx_cuda_layer_impl,
    attrs = {
        "_allowlist_function_transition": attr.label(
            default = "@bazel_tools//tools/allowlists/function_transition_allowlist",
        ),
        "srcs": attr.label_list(
            allow_empty = False,
            cfg = _onnx_cuda,
        ),
    },
)
