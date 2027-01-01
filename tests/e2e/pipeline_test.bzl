"""Defines the per-scenario runfiles and Docker isolation contract."""

load("@rules_oci//oci:defs.bzl", "oci_load")
load("@rules_python//python:defs.bzl", "py_test")
load("//build:testing.bzl", "DOCKER_E2E_TEST_EXEC_PROPERTIES")

def pipeline_e2e_test(name, src, deps, data = [], intake = False, scribe = False, vision = False, tags = [], extra_images = [], environment = {}, vision_database = False, intake_engine = "jvm", coverage_environment = None):
    """Declares only the images the scenario can start."""
    images = ["gateway", "registry", "studio", "execution"]
    if intake:
        if intake_engine not in ["jvm", "native"]:
            fail("Unsupported Intake image profile")
        images.append("intake_" + intake_engine)
    if vision:
        images += ["vision_native_ingress", "vision_native_local_fixture", "vision_authz_relay"]
    if vision or vision_database:
        images.append("vision_postgres_admin")
    if scribe:
        images += ["scribe", "mcp", "chat_model"]
    images += extra_images

    streaming = intake or vision or vision_database
    streaming_data = [
        "//schemas:avro_schema",
        "//tests/e2e/fixtures:e2e_inference_model.py",
        "//tests/e2e/fixtures:vision_sitecustomize.py",
    ] if streaming else []

    env = dict(environment, GALADRIL_E2E_IMAGES = " ".join(images), GALADRIL_E2E_INTAKE = intake_engine)
    if coverage_environment:
        env = select({
            ":coverage": dict(env, **coverage_environment),
            "//conditions:default": env,
        })

    # Compose still pulls infrastructure and browser dependencies at execution.
    # Cache the OCI artifacts while re-running the live test in a clean daemon.
    py_test(
        name = name,
        size = "enormous" if streaming else "large",
        timeout = "eternal",
        srcs = [src],
        main = src,
        data = [":compose_runtime_configuration"] + [":load_" + image for image in images] + streaming_data + data,
        deps = [":e2e_environment", "@pip//pytest"] + deps,
        env = env,
        # Kratos and Studio still need their cold-start budget without Vision.
        exec_properties = DOCKER_E2E_TEST_EXEC_PROPERTIES,
        legacy_create_init = False,
        tags = [
            "exclusive-if-local",
            "integration",
            "no-cache",
            "no-sandbox",
            "requires-docker",
        ] + tags,
    )

def vision_cpu_e2e_tests():
    """Run the same CPU scenario in independently isolated test actions."""
    oci_load(
        name = "load_vision_postgres_admin",
        image = select({
            "@platforms//cpu:arm64": "//platform/vision/src/galadril_vision/connectors/postgres:database_admin_arm64",
            "@platforms//cpu:x86_64": "//platform/vision/src/galadril_vision/connectors/postgres:database_admin_amd64",
            "//conditions:default": "//platform/vision/src/galadril_vision/connectors/postgres:database_admin_amd64",
        }),
        repo_tags = ["local/galadril-vision-postgres-admin:e2e"],
    )

    for profile in ["ingress", "local", "ray_cpu", "local_fixture", "ray_cpu_fixture"]:
        oci_load(
            name = "load_vision_native_" + profile,
            image = select({
                "@platforms//cpu:arm64": "//platform/vision/rust:" + profile + "_arm64",
                "@platforms//cpu:x86_64": "//platform/vision/rust:" + profile + "_amd64",
                "//conditions:default": "//platform/vision/rust:" + profile + "_amd64",
            }),
            repo_tags = ["local/galadril-vision-native-" + profile.replace("_", "-") + ":e2e"],
            testonly = profile.endswith("_fixture"),
        )

    for mode, extras in [
        ("rust-local", ["vision_native_ingress", "vision_native_local_fixture"]),
        ("rust-ray-managed", ["vision_native_ingress", "vision_native_ray_cpu_fixture"]),
    ]:
        scenarios = [
            ("vision_cpu_", {}),
            ("vision_cpu_load_", {"GALADRIL_E2E_VISION_CPU_LOAD": "1"}),
        ]
        scenarios.append((
            "vision_cpu_load_two_slots_",
            {
                "GALADRIL_E2E_VISION_CPU_LOAD": "1",
                "GALADRIL_E2E_VISION_NATIVE_SLOTS": "2",
            },
        ))
        for prefix, environment in scenarios:
            pipeline_e2e_test(
                name = prefix + mode.replace("-", "_"),
                src = "test_vision_cpu_lifecycle.py",
                intake = True,
                vision_database = True,
                extra_images = extras,
                data = ["//platform/vision/rust:sql/ray_runtime_journal.sql"] if mode == "rust-ray-managed" else [],
                environment = dict(environment, GALADRIL_E2E_VISION_CPU_MODE = mode),
                tags = ["benchmark", "manual"],
                deps = [
                    ":e2e_assertions",
                    ":e2e_clients",
                    ":empirical_data_support",
                    ":gateway_scenario",
                    ":pipeline_ingestion",
                    ":pipeline_publication",
                    ":vision_cpu_fixture",
                    ":vision_cpu_load",
                    "//platform/pipeline/src/galadril_pipeline",
                    "@pip//psycopg",
                ],
            )

def vision_kafka_smoke_tests():
    """Verify one authorized observation and one durable sink in each runtime."""
    oci_load(
        name = "load_vision_authz_relay",
        image = select({
            "@platforms//cpu:arm64": "//platform/vision/src/galadril_vision/connectors/authz:relay_arm64",
            "@platforms//cpu:x86_64": "//platform/vision/src/galadril_vision/connectors/authz:relay_amd64",
            "//conditions:default": "//platform/vision/src/galadril_vision/connectors/authz:relay_amd64",
        }),
        repo_tags = ["local/galadril-vision-authz-relay:e2e"],
    )

    local_images = ["vision_native_ingress", "vision_native_local_fixture", "vision_authz_relay"]
    for mode, extras, workload in [
        ("rust-local", local_images, False),
        ("rust-ray-managed", ["vision_native_ingress", "vision_native_ray_cpu_fixture", "vision_authz_relay"], False),
        ("rust-local", local_images, True),
    ]:
        environment = {
            "GALADRIL_E2E_VISION_CPU_MODE": mode,
            "GALADRIL_E2E_VISION_SIGLIP": "1",
        }
        if workload:
            environment["GALADRIL_E2E_VISION_KAFKA_LOAD"] = "1"
        pipeline_e2e_test(
            name = ("vision_kafka_load_" if workload else "vision_kafka_smoke_") + mode.replace("-", "_"),
            src = "test_vision_kafka_smoke.py",
            intake = True,
            vision_database = True,
            extra_images = extras,
            data = ["//tests/e2e/fixtures:vision_kafka_siglip2.py"] + (
                ["//platform/vision/rust:sql/ray_runtime_journal.sql"] if mode == "rust-ray-managed" else []
            ) + (["//tests/e2e/fixtures:retail_local_load.csv"] if workload else []),
            environment = environment,
            tags = ["manual"] + (["benchmark"] if workload else []),
            deps = [
                ":e2e_assertions",
                ":e2e_clients",
                ":empirical_data_support",
                ":gateway_scenario",
                ":pipeline_publication",
                ":vision_cpu_fixture",
                ":vision_kafka_artifacts",
                ":vision_kafka_input",
                ":vision_kafka_load",
                "//platform/pipeline/src/galadril_pipeline",
                "@pip//psycopg",
                "@pip//pydantic",
            ],
        )


def scientific_tests():
    """Opt-in shared stack qualifications with pinned public projections."""
    for variant in ["local", "ray", "compare", "single", "denial", "pilot_local", "pilot_ray", "hour_local", "hour_ray"]:
        mode = variant.removeprefix("pilot_").removeprefix("hour_")
        pipeline_e2e_test(
            name = "scientific_" + variant,
            src = "test_scientific.py",
            intake = True,
            vision = True,
            extra_images = ["vision_native_ray_cpu_fixture"] if mode in ["ray", "compare", "denial"] else [],
            tags = ["manual", "benchmark"],
            data = [
                "environment/scientific.yaml",
                "//platform/vision/rust:sql/ray_runtime_journal.sql",
                "dashboard/scientific-live.spec.ts",
                "dashboard/package-lock.json",
                "dashboard/package.json",
                "dashboard/wire.ts",
            ] + native.glob(["scientific_inputs/machine.csv", "scientific_inputs/river.csv"], allow_empty = True),
            environment = {
                "GALADRIL_E2E_SCIENTIFIC": "1",
                "GALADRIL_E2E_SCIENTIFIC_SCENARIO": mode,
                "GALADRIL_E2E_SCIENTIFIC_WINDOW": "1h" if variant.startswith("hour_") else "15m",
                "GALADRIL_E2E_SCIENTIFIC_VOLUME": "pilot" if variant.startswith("pilot_") else "standard",
                "GALADRIL_E2E_VISION_CPU_MODE": "rust-ray-managed" if mode == "ray" else "rust-local",
            },
            deps = [
                ":e2e_assertions",
                ":e2e_authentication",
                ":e2e_clients",
                ":gateway_scenario",
                "//benchmarks/science:contracts",
                "//benchmarks/science/models:models",
                "//benchmarks/science/transport",
                "//tests/e2e/scientific:live",
                "//tests/e2e/scientific:acquire",
                "//tests/e2e/scientific:outcomes",
                "//tests/e2e/scientific:studio",
                "//tests/e2e/scientific:scope",
                "//tests/e2e/scientific:resources",
                "//tests/e2e/scientific:provision",
            ],
        )
