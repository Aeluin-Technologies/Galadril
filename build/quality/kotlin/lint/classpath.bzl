"""Expose the actual Kotlin runtime dependencies to Detekt's embedded compiler."""

load("@rules_java//java:defs.bzl", "JavaInfo")

def _classpath_impl(ctx):
    jars = [
        jar
        for jar in ctx.attr.library[JavaInfo].transitive_runtime_jars.to_list()
        if not jar.short_path.startswith("services/intake-kotlin/") or
           jar.short_path.startswith("services/intake-kotlin/bindings/java/") or
           jar.short_path.startswith("services/intake-kotlin/acquisition/") or
           jar.short_path.startswith("services/intake-kotlin/telemetry/")
    ]
    manifest = ctx.actions.declare_file(ctx.label.name + ".txt")
    ctx.actions.write(manifest, "\n".join([jar.short_path for jar in jars]))
    return [DefaultInfo(files = depset([manifest]), runfiles = ctx.runfiles(files = jars + [manifest]))]

lint_classpath = rule(
    implementation = _classpath_impl,
    attrs = {"library": attr.label(mandatory = True, providers = [JavaInfo])},
)
