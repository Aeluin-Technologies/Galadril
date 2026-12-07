"""Expose the Rust toolchain's native coverage tools to the launcher test."""

_RUST_TOOLCHAIN = "@rules_rust//rust:toolchain_type"

def _launcher_coverage_tools_impl(ctx):
    rust = ctx.toolchains[_RUST_TOOLCHAIN]
    return [
        DefaultInfo(files = depset(rust.llvm_lib)),
        OutputGroupInfo(
            cov = depset([rust.llvm_cov]),
            profdata = depset([rust.llvm_profdata]),
        ),
    ]

launcher_coverage_tools = rule(
    implementation = _launcher_coverage_tools_impl,
    toolchains = [_RUST_TOOLCHAIN],
)
