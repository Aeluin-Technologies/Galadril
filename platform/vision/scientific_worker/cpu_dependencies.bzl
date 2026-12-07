"""Guards the configured Local scientific worker's Linux dependencies."""

load("@bazel_skylib//lib:unittest.bzl", "analysistest", "asserts")

_ScientificDependencies = provider(fields = ["accelerators", "cpu_torch"])
_RUNTIME_EDGES = ["deps", "data", "actual", "venv", "resolutions"]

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
    )]

_dependencies = aspect(
    implementation = _dependencies_impl,
    attr_aspects = _RUNTIME_EDGES,
)

def _local_cpu_impl(ctx):
    env = analysistest.begin(ctx)
    dependencies = analysistest.target_under_test(env)[_ScientificDependencies]
    asserts.equals(
        env,
        [],
        dependencies.accelerators.to_list(),
        "Local scientific workers must exclude CUDA libraries",
    )
    asserts.true(
        env,
        bool(dependencies.cpu_torch.to_list()),
        "Local scientific workers must include the locked CPU Torch wheel",
    )
    return analysistest.end(env)

linux_amd64_local_cpu_test = analysistest.make(
    _local_cpu_impl,
    config_settings = {"//command_line_option:platforms": str(Label("//:linux_amd64"))},
    extra_target_under_test_aspects = [_dependencies],
)

linux_arm64_local_cpu_test = analysistest.make(
    _local_cpu_impl,
    config_settings = {"//command_line_option:platforms": str(Label("//:linux_arm64"))},
    extra_target_under_test_aspects = [_dependencies],
)
