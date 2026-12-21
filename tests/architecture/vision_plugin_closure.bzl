"""Prove the shipped Vision executables do not package or link concrete plugins."""

load("@bazel_skylib//lib:unittest.bzl", "analysistest", "asserts")

_PluginClosure = provider(fields = ["packages"])
_CLOSURE_EDGES = ["actual", "compile_data", "data", "deps", "proc_macro_deps", "resolutions", "venv", "src", "srcs", "jars", "roots", "runtime_deps"]
_PLUGIN_PATHS = ["/galadril_plugins/", "/plugins/law/", "/plugins/utils/", "/plugins/recours_contentieux_administratif/", "/plugins/contentieux_judiciaire/"]

def _concrete_plugin(file):
    path = "/" + file.short_path
    return any([package in path for package in _PLUGIN_PATHS])

def _plugin_closure_impl(target, ctx):
    local_packages = [
        file.short_path
        for file in target[DefaultInfo].files.to_list()
        if _concrete_plugin(file)
    ]
    package = "/" + target.label.package + "/"
    if any([plugin in package for plugin in _PLUGIN_PATHS]):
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
    attrs = {"scientific": attr.bool(default = True)},
    config_settings = {
        "//command_line_option:extra_execution_platforms": [
            str(Label("//build:rbe_network_linux_x86_64")),
            str(Label("//build:rbe_network_linux_arm64")),
        ],
        "//command_line_option:platforms": str(Label("//:linux_amd64")),
    },
    extra_target_under_test_aspects = [_plugin_closure],
)
