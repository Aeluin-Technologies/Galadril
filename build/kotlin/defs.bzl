"""Shared Kotlin compilation policy for all Galadril libraries and tests."""

load("@rules_kotlin//kotlin:jvm.bzl", _kt_jvm_library = "kt_jvm_library")

def kt_jvm_library(name, srcs, **kwargs):
    """Compile a Kotlin library with the workspace API and warning policy."""
    _kt_jvm_library(
        name = name,
        srcs = srcs,
        kotlinc_opts = "//build/kotlin:strict",
        **kwargs
    )

def _original_jars_impl(ctx):
    if not ctx.configuration.coverage_enabled:
        return [DefaultInfo(files = depset(ctx.files.srcs))]

    outputs = []
    for jar in ctx.files.srcs:
        original = ctx.actions.declare_file(ctx.label.name + "/" + jar.basename)
        ctx.actions.run(
            executable = ctx.executable._extract,
            arguments = [jar.path, original.path],
            inputs = [jar],
            outputs = [original],
            mnemonic = "OriginalJvmClasses",
        )
        outputs.append(original)
    return [DefaultInfo(files = depset(outputs))]

original_jars = rule(
    implementation = _original_jars_impl,
    doc = "Expose the original classes for packaging and tools while tests run with Bazel probes.",
    attrs = {
        "srcs": attr.label_list(allow_files = [".jar"], mandatory = True),
        "_extract": attr.label(
            default = Label("//build/kotlin:original_jar"),
            executable = True,
            cfg = "exec",
        ),
    },
)
