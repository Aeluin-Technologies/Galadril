"""Reproduce the fixed OCI path without a user-configurable executable."""

def _binding_fixture_impl(ctx):
    files = ctx.runfiles(symlinks = {"intake-bindings": ctx.file.executable})
    return [DefaultInfo(runfiles = files)]

binding_fixture = rule(
    implementation = _binding_fixture_impl,
    attrs = {"executable": attr.label(allow_single_file = True, mandatory = True)},
)
