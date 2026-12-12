"""Give each inventory test one fixed layout in its own runfiles tree."""

def _image_runfiles_impl(ctx):
    layout = ctx.file.image
    return [DefaultInfo(runfiles = ctx.runfiles(
        symlinks = {"tests/architecture/image-under-test": layout},
    ))]

image_runfiles = rule(
    implementation = _image_runfiles_impl,
    attrs = {"image": attr.label(allow_single_file = True, mandatory = True)},
)
