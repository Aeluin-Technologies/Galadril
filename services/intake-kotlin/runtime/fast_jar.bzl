"""Preserve Maven identities across rules_quarkus fast-jar assembly."""

def _verified_layout(ctx):
    layout = ctx.actions.declare_directory(ctx.label.name + "-layout")
    inputs = [ctx.file.src, ctx.file.queues, ctx.file.trace]
    ctx.actions.run(
        executable = ctx.executable._assembler,
        inputs = inputs,
        outputs = [layout],
        arguments = [source.path for source in inputs] + [layout.path],
        mnemonic = "VerifyFastJar",
    )
    return [DefaultInfo(files = depset([layout]))]

verified_layout = rule(
    implementation = _verified_layout,
    attrs = {
        "src": attr.label(allow_single_file = True, mandatory = True),
        "queues": attr.label(allow_single_file = [".jar"], mandatory = True, cfg = "exec"),
        "trace": attr.label(allow_single_file = [".jar"], mandatory = True, cfg = "exec"),
        "_assembler": attr.label(
            default = ":verify_layout",
            cfg = "exec",
            executable = True,
        ),
    },
)
