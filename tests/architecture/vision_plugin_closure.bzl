"""Prove the shipped host executables do not package or link concrete plugins."""

load("@bazel_skylib//lib:unittest.bzl", "analysistest", "asserts")

_PluginClosure = provider(fields = ["packages"])
_CLOSURE_EDGES = ["actual", "compile_data", "data", "deps", "proc_macro_deps", "resolutions", "venv", "src", "srcs", "jars", "roots", "runtime_deps"]
_SDK_DISTRIBUTIONS = ["galadril_plugin_sdk", "galadril_plugin_runtime", "galadril_plugin_clients"]

def _concrete_plugin(file):
    path = "/" + file.short_path
    if path.startswith("/plugins/") or "/galadril_plugins/" in path or "+application_" in path or path.startswith("/../application_"):
        return True
    if file.extension == "whl":
        distribution = file.basename.split("-")[0].lower()
        return distribution.startswith("galadril_plugin_") and distribution not in _SDK_DISTRIBUTIONS
    return False

def _plugin_closure_impl(target, ctx):
    local_packages = [
        file.short_path
        for file in target[DefaultInfo].files.to_list()
        if _concrete_plugin(file)
    ]
    package = "/" + target.label.package + "/"
    if package.startswith("/plugins/") or "/galadril_plugins/" in package or package == "/tests/compatibility/":
        local_packages.append(str(target.label))
    dependencies = []
    for edge in _CLOSURE_EDGES:
        values = getattr(ctx.rule.attr, edge, [])
        if type(values) == "dict":
            values = values.keys()
        elif type(values) != "list":
            values = [values]
        dependencies.extend([
            dep[_PluginClosure].packages
            for dep in values
            if type(dep) == "Target" and _PluginClosure in dep
        ])
    return [_PluginClosure(packages = depset(local_packages, transitive = dependencies))]

_plugin_closure = aspect(
    implementation = _plugin_closure_impl,
    attr_aspects = _CLOSURE_EDGES,
)

def _vision_plugin_closure_test_impl(ctx):
    env = analysistest.begin(ctx)
    worker = analysistest.target_under_test(env)
    runfiles = worker[DefaultInfo].default_runfiles.files.to_list()
    asserts.true(
        env,
        worker[DefaultInfo].files_to_run.executable != None,
        "Inspect a deployed executable rather than a source-only target",
    )
    if ctx.attr.isolated_proposal:
        paths = ["/" + file.short_path for file in runfiles]
        asserts.true(env, any(["/galadril_proposal_worker/worker.py" in path for path in paths]), "Missing proposal entrypoint")
        forbidden = [
            "/galadril_plugin_clients/",
            "/galadril_mcp_core/",
            "/galadril_scribe/",
            "/galadril_plugin_runtime/credentials.py",
            "/galadril_plugin_runtime/instances.py",
            "/galadril_plugin_runtime/ingestion.py",
            "/galadril_execution_adapter/ray_backend.py",
        ]
        unexpected = [path for path in paths if any([fragment in path for fragment in forbidden])]
        asserts.equals(env, [], unexpected, "Proposal worker contains service adapters")
    if ctx.attr.scientific:
        asserts.true(
            env,
            any(["/galadril_scientific_worker/" in ("/" + file.short_path) for file in runfiles]),
            "Inspect the packaged scientific worker runfiles",
        )
    packages = sorted(depset(
        [file.short_path for file in runfiles if _concrete_plugin(file)],
        transitive = [worker[_PluginClosure].packages],
    ).to_list())
    asserts.true(
        env,
        not packages,
        "{} includes {} files or targets from concrete plugins: {}".format(worker.label, len(packages), packages[:8]),
    )
    return analysistest.end(env)

vision_plugin_closure_test = analysistest.make(
    _vision_plugin_closure_test_impl,
    attrs = {
        "isolated_proposal": attr.bool(default = False),
        "scientific": attr.bool(default = True),
    },
    config_settings = {
        "//command_line_option:extra_execution_platforms": [
            str(Label("//build:rbe_network_linux_x86_64")),
            str(Label("//build:rbe_network_linux_arm64")),
        ],
        "//command_line_option:platforms": str(Label("//:linux_amd64")),
    },
    extra_target_under_test_aspects = [_plugin_closure],
)
