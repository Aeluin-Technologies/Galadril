"""Only the locked environment builder has network access."""

load("@rules_shell//shell:sh_test.bzl", "sh_test")

PY313 = "docker://docker.io/library/python@sha256:2250ab58be81eeb3fc8bf1aed26c0cf3f3067a82646d2d769e032613e7432d7f"
PY311 = "docker://docker.io/library/python@sha256:868a6a1e674d0095a1d8b8c1521a647d7fe811ce10f30a25cad6ab056e921411"

def environment(name, image):
    """Build only pinned wheels. The archive never contains benchmark inputs."""
    lock = "audit/" + name + "-requirements.txt"
    native.genrule(
        name = name + "_wheels",
        srcs = [lock, "@amarth_reference_uv//file"],
        outs = [name + "-wheels.tar.gz"],
        cmd = "bash $(location audit/wheels.sh) $(location @amarth_reference_uv//file) $(location %s) $@" % lock,
        tools = ["audit/wheels.sh"],
        exec_properties = {
            "EstimatedFreeDiskBytes": "10GB",
            "EstimatedMemory": "6GB",
            "container-image": image,
            "network": "external",
            "workload-isolation-type": "firecracker",
        },
        tags = ["manual", "requires-network"],
        testonly = True,
    )

def reference_test(name, env, image, sources = [], driver = ":replay"):
    """Replay the same Rust decisions under a fresh, private Python prefix."""
    wheels = ":" + env + "_wheels"
    sh_test(
        name = name + "_test",
        size = "large",
        timeout = "long",
        srcs = ["audit/reference.sh"],
        args = [name, "$(rootpath %s)" % wheels, "$(rootpath %s)" % driver],
        data = [
            wheels,
            driver,
            "audit/panel.py",
            "audit/references.json",
        ] + sources,
        exec_properties = {
            "test.EstimatedFreeDiskBytes": "8GB",
            "test.EstimatedMemory": "6GB",
            "test.container-image": image,
            "test.network": "off",
            "test.workload-isolation-type": "firecracker",
        },
        tags = ["manual", "benchmark"],
    )
