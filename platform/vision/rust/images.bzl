"""Builds opt-in Vision controller images from the existing pinned bases."""

load("//build:oci_test.bzl", "multiarch_index_test")
load("@aspect_rules_py//py:defs.bzl", "py_image_layer")
load("@bazel_lib//lib:transitions.bzl", "platform_transition_filegroup")
load("@rules_oci//oci:defs.bzl", "oci_image", "oci_image_index", "oci_load")
load("@rules_pkg//pkg:tar.bzl", "pkg_tar")

def vision_images():
    """Packages the native controller and the selected trusted child."""
    pkg_tar(
        name = "native_image_layer",
        srcs = [":worker"],
        mode = "0555",
        package_dir = "/usr/local/bin",
    )

    for profile, child in [
        ("ingress", None),
        ("local", "//platform/vision/scientific_worker:local_worker"),
        ("ray", "//platform/vision/scientific_worker:worker"),
        ("ray_cpu", "//platform/vision/scientific_worker:ray_cpu_worker"),
        ("local_fixture", "//platform/vision/scientific_worker:local_fixture_worker"),
        ("ray_cpu_fixture", "//platform/vision/scientific_worker:ray_cpu_fixture_worker"),
    ]:
        fixture = profile.endswith("_fixture")
        layers = [":native_image_layer"]
        if child != None:
            py_image_layer(
                name = profile + "_scientific_layer",
                binary = child,
                testonly = fixture,
                layer_tier = "//platform/vision/src/galadril_vision:vision_layer_tier",
                warn_remote_cache_threshold_mb = 1024,
            )
            layers.append(":" + profile + "_scientific_layer")

        oci_image(
            name = profile + "_linux",
            base = "@distroless_cc" if child == None else "@bristroless_python",
            cmd = ["/etc/galadril/vision.json"],
            entrypoint = ["/usr/local/bin/worker"],
            tars = layers,
            user = "1000:1000",
            testonly = fixture,
        )
        for arch in ["amd64", "arm64"]:
            platform_transition_filegroup(
                name = profile + "_" + arch,
                srcs = [":" + profile + "_linux"],
                target_platform = "//:linux_" + arch,
                testonly = fixture,
                visibility = ["//tests/e2e:__pkg__"],
            )

        if fixture:
            continue

        oci_image_index(
            name = profile + "_images",
            images = [":" + profile + "_amd64", ":" + profile + "_arm64"],
            visibility = ["//visibility:public"],
        )
        oci_load(
            name = profile + "_load",
            image = select({
                "@platforms//cpu:arm64": ":" + profile + "_arm64",
                "@platforms//cpu:x86_64": ":" + profile + "_amd64",
            }),
            repo_tags = ["galadril-vision-native-" + profile + ":local"],
            tags = ["manual"],
        )
        multiarch_index_test(
            name = profile + "_multiarch_index_test",
            target_under_test = ":" + profile + "_images",
        )
