"""Builds the Vision controller images from the pinned runtime bases."""

load("//build:oci_test.bzl", "multiarch_index_test")
load("//machine-learning/galadril-inference/src/galadril_inference/models:onnx_runtime.bzl", "onnx_cuda_layer")
load("//platform/vision/scientific_worker:cpu_dependencies.bzl", "onnx_dependencies_test")
load("@aspect_rules_py//py:defs.bzl", "py_image_layer")
load("@bazel_lib//lib:copy_file.bzl", "copy_file")
load("@bazel_lib//lib:transitions.bzl", "platform_transition_filegroup")
load("@rules_oci//oci:defs.bzl", "oci_image", "oci_image_index", "oci_load", "oci_push")
load("@rules_pkg//pkg:tar.bzl", "pkg_tar")

def vision_images():
    """Packages the native controller and the selected trusted child."""
    pkg_tar(
        name = "native_image_layer",
        srcs = [":worker"],
        mode = "0555",
        package_dir = "/usr/local/bin",
    )

    copy_file(
        name = "isolated_plugin_executable",
        src = "//platform/vision/plugin_launcher:isolated_plugin",
        out = "isolated-plugin",
        is_executable = True,
    )
    pkg_tar(
        name = "isolated_plugin_image_layer",
        srcs = [":isolated_plugin_executable"],
        mode = "0555",
        package_dir = "/usr/local/bin",
    )
    oci_image(
        name = "plugin_local_linux",
        base = "@distroless_cc",
        cmd = ["/etc/galadril/vision.json"],
        entrypoint = ["/usr/local/bin/worker"],
        tars = [":native_image_layer", ":isolated_plugin_image_layer"],
        target_compatible_with = ["@platforms//cpu:x86_64", "@platforms//os:linux"],
        testonly = True,
        user = "1000:1000",
    )
    platform_transition_filegroup(
        name = "plugin_local_amd64",
        srcs = [":plugin_local_linux"],
        target_platform = "//:linux_amd64",
        testonly = True,
        visibility = ["//tests/e2e:__pkg__"],
    )

    for profile, child in [
        ("ingress", None),
        ("local", "//platform/vision/scientific_worker:local_worker"),
        ("ray", "//platform/vision/scientific_worker:worker"),
        ("ray_cpu", "//platform/vision/scientific_worker:ray_cpu_worker"),
        ("ray_onnx_gpu", "//platform/vision/scientific_worker:ray_onnx_gpu_worker"),
        ("local_fixture", "//platform/vision/scientific_worker:local_fixture_worker"),
        ("ray_cpu_fixture", "//platform/vision/scientific_worker:ray_cpu_fixture_worker"),
    ]:
        fixture = profile.endswith("_fixture")
        onnx_gpu = profile == "ray_onnx_gpu"
        layers = [":native_image_layer"]
        if child != None:
            py_image_layer(
                name = profile + "_scientific_layer",
                binary = child,
                testonly = fixture,
                layer_tier = "//platform/vision/src/galadril_vision:vision_layer_tier",
                warn_remote_cache_threshold_mb = 1024,
            )
            scientific_layer = ":" + profile + "_scientific_layer"
            if onnx_gpu:
                onnx_cuda_layer(name = "ray_onnx_cuda_layer", srcs = [scientific_layer])
                scientific_layer = ":ray_onnx_cuda_layer"
            layers.append(scientific_layer)

        oci_image(
            name = profile + "_linux",
            visibility = ["//tests/architecture:__pkg__"],
            base = "@distroless_cc" if child == None else "@bristroless_python",
            cmd = ["/etc/galadril/vision.json"],
            entrypoint = ["/usr/local/bin/worker"],
            tars = layers,
            target_compatible_with = ["@platforms//cpu:x86_64", "@platforms//os:linux"] if onnx_gpu else [],
            user = "1000:1000",
            testonly = fixture,
        )
        for arch in (["amd64"] if onnx_gpu else ["amd64", "arm64"]):
            platform_transition_filegroup(
                name = profile + "_" + arch,
                srcs = [":" + profile + "_linux"],
                target_platform = "//:linux_" + arch,
                testonly = fixture,
                visibility = ["//tests/e2e:__pkg__"],
            )

            if profile in ["local", "ray", "ray_cpu", "ray_onnx_gpu"]:
                name = profile + "_" + arch
                onnx_dependencies_test(
                    name = name + "_onnx_dependencies_test",
                    target_under_test = ":" + name,
                    expected_runtime = "onnxruntime_gpu" if onnx_gpu else "onnxruntime",
                )

        if onnx_gpu:
            oci_load(
                name = "ray_onnx_gpu_load",
                image = ":ray_onnx_gpu_amd64",
                repo_tags = ["galadril-vision-native-ray_onnx_gpu:local"],
                tags = ["manual"],
            )

        if fixture or onnx_gpu:
            continue

        oci_image_index(
            name = profile + "_images",
            images = [":" + profile + "_amd64", ":" + profile + "_arm64"],
            visibility = ["//visibility:public"],
        )
        if profile in ["ingress", "local"]:
            oci_push(
                name = "push_" + profile,
                image = ":" + profile + "_images",
                remote_tags = "//:stamped_tags",
                repository = "ghcr.io/aeluin-technologies/galadril-vision-native-" + profile,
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
