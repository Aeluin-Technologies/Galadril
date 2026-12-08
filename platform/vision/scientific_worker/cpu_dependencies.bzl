"""Guards the configured scientific image and worker dependency closures."""

load("@bazel_skylib//lib:unittest.bzl", "analysistest", "asserts")

_ScientificDependencies = provider(fields = ["accelerators", "cpu_torch", "onnx_runtimes"])
_RUNTIME_EDGES = ["actual", "binaries", "data", "deps", "resolutions", "srcs", "tars", "venv"]

def _dependencies_impl(target, ctx):
    label = target.label
    repository = label.repo_name.replace("-", "_")
    package = label.package.replace("-", "_")
    generated = repository.split("__")
    if len(generated) > 2 and generated[0].endswith("whl_install"):
        package = generated[2]

    accelerator = (
        package.startswith("nvidia_") or
        package.startswith("cuda_") or
        package in ["triton", "pytorch_triton", "onnxruntime_gpu"] or
        (package in ["torch", "torchvision"] and "__galadril__" in repository)
    )
    cpu_torch = package == "torch" and "__hipporag_cpu_galadril__" in repository

    dependencies = []
    for field in _RUNTIME_EDGES:
        values = getattr(ctx.rule.attr, field, [])
        if type(values) == "dict":
            values = values.keys()
        elif type(values) != "list":
            values = [values]
        dependencies.extend([
            dep[_ScientificDependencies]
            for dep in values
            if type(dep) == "Target" and _ScientificDependencies in dep
        ])

    return [_ScientificDependencies(
        accelerators = depset(
            direct = [str(label)] if accelerator else [],
            transitive = [dep.accelerators for dep in dependencies],
        ),
        cpu_torch = depset(
            direct = [str(label)] if cpu_torch else [],
            transitive = [dep.cpu_torch for dep in dependencies],
        ),
        onnx_runtimes = depset(
            direct = [package] if package in ["onnxruntime", "onnxruntime_gpu"] else [],
            transitive = [dep.onnx_runtimes for dep in dependencies],
        ),
    )]

_dependencies = aspect(
    implementation = _dependencies_impl,
    attr_aspects = _RUNTIME_EDGES,
)

def _cpu_dependencies_test_impl(ctx):
    env = analysistest.begin(ctx)
    dependencies = analysistest.target_under_test(env)[_ScientificDependencies]
    asserts.equals(
        env,
        [],
        dependencies.accelerators.to_list(),
        "CPU scientific workers must exclude CUDA libraries",
    )
    asserts.true(
        env,
        bool(dependencies.cpu_torch.to_list()),
        "CPU scientific workers must include the locked CPU Torch wheel",
    )
    return analysistest.end(env)

_EXECUTION_PLATFORMS = [
    str(Label("//build:rbe_network_linux_x86_64")),
    str(Label("//build:rbe_network_linux_arm64")),
]

_linux_amd64_cpu_test = analysistest.make(
    _cpu_dependencies_test_impl,
    config_settings = {
        "//command_line_option:extra_execution_platforms": _EXECUTION_PLATFORMS,
        "//command_line_option:platforms": str(Label("//:linux_amd64")),
    },
    extra_target_under_test_aspects = [_dependencies],
)

_linux_arm64_cpu_test = analysistest.make(
    _cpu_dependencies_test_impl,
    config_settings = {
        "//command_line_option:extra_execution_platforms": _EXECUTION_PLATFORMS,
        "//command_line_option:platforms": str(Label("//:linux_arm64")),
    },
    extra_target_under_test_aspects = [_dependencies],
)

def scientific_cpu_dependencies_tests(name, worker):
    """Creates closure tests for both supported Linux architectures."""
    _linux_amd64_cpu_test(
        name = name + "_dependencies_amd64_test",
        target_under_test = worker,
    )
    _linux_arm64_cpu_test(
        name = name + "_dependencies_arm64_test",
        target_under_test = worker,
    )

def _onnx_dependencies_test_impl(ctx):
    env = analysistest.begin(ctx)
    dependencies = analysistest.target_under_test(env)[_ScientificDependencies]
    asserts.equals(
        env,
        [ctx.attr.expected_runtime],
        sorted(dependencies.onnx_runtimes.to_list()),
        "The scientific image must package exactly one ONNX Runtime distribution",
    )
    return analysistest.end(env)

onnx_dependencies_test = analysistest.make(
    _onnx_dependencies_test_impl,
    attrs = {"expected_runtime": attr.string(mandatory = True)},
    config_settings = {
        "//command_line_option:extra_execution_platforms": _EXECUTION_PLATFORMS,
    },
    extra_target_under_test_aspects = [_dependencies],
)
