"""Docker deployment contracts for Registry-owned artifact persistence."""

from __future__ import annotations

import unittest
from pathlib import Path

from infrastructure.docker.tests.configuration import (
    load_json,
    load_yaml,
    mapping,
    records,
    sequence,
    strings,
    text,
)

ROOT = Path(__file__).parent.parent
OBSERVABILITY_ROOT = ROOT.parent / "observability"


def services(filename: str) -> dict[str, object]:
    """Read the service map of a checked-in Compose fragment."""
    return mapping(load_yaml(ROOT / filename)["services"])


class ComposeContractTest(unittest.TestCase):
    def test_grafana_includes_the_offline_data_sources(self) -> None:
        image = text(
            mapping(services("observability.yaml")["grafana"])["image"]
        )
        self.assertNotIn("-slim", image)

    def test_trace_state_remains_a_propagation_field(self) -> None:
        config = load_yaml(OBSERVABILITY_ROOT / "otel-collector.yaml")
        processors = mapping(config["processors"])
        privacy = mapping(processors["transform/operational_privacy"])
        spans = records(privacy["trace_statements"])[0]
        self.assertEqual(spans["context"], "span")
        self.assertIn('set(span.trace_state, "")', strings(spans["statements"]))

    def test_operational_dashboards_reference_provisioned_data_sources(
        self,
    ) -> None:
        dashboards: dict[str, dict[str, object]] = {}
        for path in sorted(
            (OBSERVABILITY_ROOT / "dashboards/services").glob("*.json")
        ):
            document = load_json(path)
            title = text(document["title"])
            self.assertNotIn(title, dashboards)
            dashboards[title] = document

        for title in (
            "Galadril Overview",
            "Pipeline Performance",
            "Authorization & GOL",
            "Database Performance",
            "Kafka & Ray",
            "Error Analysis",
            "Observability Health",
            "CI Performance",
            "Galadril / Intake / Streaming",
        ):
            panels = records(dashboards[title]["panels"])
            self.assertTrue(panels)
            for panel in panels:
                for target in records(panel.get("targets", [])):
                    source = mapping(
                        target.get("datasource", panel.get("datasource"))
                    )
                    self.assertIn(
                        source["uid"],
                        {"grafana", "mimir", "loki", "tempo", "pyroscope"},
                    )

    def test_intake_runtime_queries_keep_missing_signals_visible(self) -> None:
        """Protect the provisioned Mimir queries used by live qualification."""
        board = load_json(
            OBSERVABILITY_ROOT / "dashboards/services/intake.json"
        )
        self.assertEqual(board["uid"], "galadril-intake")
        series = {
            panel["id"]: panel
            for panel in records(board["panels"])
            if panel["type"] == "timeseries"
        }
        bronze = (25, 26, 27, 28, 30, 31, 32, 33, 35, 36, 37, 38)
        acquisition = (40, 41, 42, 43, 45, 46, 47, 48)
        for number in (*bronze, *acquisition):
            with self.subTest(panel=number):
                panel = series[number]
                self.assertEqual(mapping(panel["datasource"])["uid"], "mimir")
                defaults = mapping(mapping(panel["fieldConfig"])["defaults"])
                self.assertIs(mapping(defaults["custom"])["spanNulls"], False)
                targets = records(panel["targets"])
                self.assertTrue(targets)
                for target in targets:
                    query = text(target["expr"])
                    self.assertIn('service_name="galadril-intake"', query)
                    self.assertIn('galadril_intake_engine=~"jvm|native"', query)
                    self.assertNotIn("vector(0)", query)
                    if number in (37, 40):
                        self.assertNotIn("$", query)
                    if number in (32, 33, 35, 41, 45, 46, 47, 48):
                        self.assertEqual(defaults["unit"], "short")
                        self.assertNotIn("$", query)
                        self.assertNotIn("rate(", query)

    def test_acquisition_panels_group_only_by_closed_dimensions(self) -> None:
        """Check connector families and lifecycle data without source IDs."""
        board = load_json(
            OBSERVABILITY_ROOT / "dashboards/services/intake.json"
        )
        panels = {p["id"]: p for p in records(board["panels"])}
        expected = {
            40: ("routes", "state", "sum by"),
            41: ("duration_seconds_count", "family", "sum by"),
            42: ("duration_seconds_count", "family", "rate("),
            43: ("duration_seconds_bucket", "family", "histogram_quantile("),
            45: ("duration_seconds_count", "family,outcome", "retry|error"),
            46: ("events_total", "family,event", "reconnect|saturated"),
            47: ("events_total", "family,event", "admitted|delivered|probe"),
            48: ("events_total", "family,event", "denied|rejected|failed"),
        }
        for number, (metric, labels, condition) in expected.items():
            with self.subTest(panel=number):
                targets = records(panels[number]["targets"])
                self.assertEqual(len(targets), 1)
                query = text(targets[0]["expr"])
                self.assertIn(f"galadril_intake_connector_{metric}{{", query)
                self.assertIn(condition, query)
                dimensions = ("engine", *labels.split(","))
                grouping = ["le"] if number == 43 else []
                grouping.extend(f"galadril_intake_{d}" for d in dimensions)
                self.assertIn(f"sum by ({','.join(grouping)})", query)

    def test_expensive_profiling_is_opt_in_and_backends_are_local(self) -> None:
        telemetry = services("observability.yaml")
        for service in ("profiler", "pyroscope"):
            self.assertEqual(
                mapping(telemetry[service])["profiles"],
                ["observability-benchmark", "observability-diagnostic"],
            )
        for service in (
            "otel-collector",
            "tempo",
            "mimir",
            "loki",
            "pyroscope",
            "grafana",
        ):
            with self.subTest(service=service):
                ports = strings(mapping(telemetry[service])["ports"])
                self.assertTrue(ports)
                self.assertTrue(
                    all(port.startswith("127.0.0.1:") for port in ports)
                )

    def test_local_broker_ports_stay_on_loopback(self) -> None:
        broker = services("broker.yaml")
        for service in ("redpanda", "redpanda-console"):
            ports = strings(mapping(broker[service])["ports"])
            self.assertTrue(ports)
            self.assertTrue(
                all(port.startswith("127.0.0.1:") for port in ports)
            )

    def test_gol_workload_key_is_private_to_gateway_and_vision(self) -> None:
        gateway = mapping(services("dashboard.yaml")["gateway"])
        vision = services("streaming.yaml")
        self.assertEqual(
            mapping(gateway["environment"])["GOL_WORKER_KEY_PATH"],
            "/run/gol-worker-secrets/worker-key",
        )
        for configuration in (
            gateway,
            mapping(vision["vision"]),
            mapping(vision["vision-worker"]),
        ):
            self.assertTrue(
                any(
                    not isinstance(mount, str)
                    and mapping(mount).get("target")
                    == "/run/gol-worker-secrets/worker-key"
                    for mount in sequence(configuration["volumes"])
                )
            )
        registry = mapping(services("streaming.yaml")["registry"])
        self.assertNotIn(
            "GOL_WORKER_KEY_PATH", mapping(registry["environment"])
        )

    def test_gol_compiler_and_gateway_share_explicit_approved_artifacts(
        self,
    ) -> None:
        for filename, service in (
            ("streaming.yaml", "registry"),
            ("dashboard.yaml", "gateway"),
        ):
            configuration = mapping(services(filename)[service])
            environment = mapping(configuration["environment"])
            self.assertEqual(
                environment["GOL_ARTIFACT_BUCKET"], "ontology-artifacts"
            )
            self.assertEqual(
                environment["GOL_AUTHORITY_CONFIG_PATH"],
                "/etc/galadril/gol-authorities.json",
            )
            self.assertIn(
                "${GALADRIL_GOL_AUTHORITY_PATH:-../gol/authorities.json}:/etc/galadril/gol-authorities.json:ro",
                sequence(configuration["volumes"]),
            )

    def test_mcp_image_is_published_by_the_ci_entrypoint(self) -> None:
        publication = (ROOT.parents[1] / "build/multirun.bzl").read_text()
        self.assertIn('"//services/mcp:push"', publication)

    def test_gateway_enables_the_available_scribe_runtime_by_default(
        self,
    ) -> None:
        environment = mapping(
            mapping(services("dashboard.yaml")["gateway"])["environment"]
        )
        self.assertEqual(
            environment["SCRIBE__ENABLED"], "${SCRIBE_ENABLED:-true}"
        )

    def test_scribe_has_bounded_memory_and_cpu_thread_pools(self) -> None:
        scribe = mapping(services("dashboard.yaml")["scribe"])
        self.assertEqual(scribe["mem_limit"], "${SCRIBE_MEMORY_LIMIT:-5g}")
        self.assertEqual(scribe["memswap_limit"], "${SCRIBE_MEMORY_LIMIT:-5g}")
        self.assertEqual(scribe["cpus"], "${SCRIBE_CPUS:-3}")
        environment = mapping(scribe["environment"])
        self.assertEqual(
            environment["OMP_NUM_THREADS"], "${SCRIBE_INFERENCE_THREADS:-2}"
        )
        self.assertEqual(
            environment["GALADRIL_ONNX_INTRA_OP_THREADS"],
            "${SCRIBE_INFERENCE_THREADS:-2}",
        )

    def test_scribe_cannot_inherit_a_provider_or_credential(self) -> None:
        environment = mapping(
            mapping(services("dashboard.yaml")["scribe"])["environment"]
        )
        for field in (
            "OPENAI_API_KEY",
            "MODELS",
            "DEFAULT_MODEL",
            "EMBEDDING_ENCODERS",
            "DOCUMENT_EXTRACTION_MODEL",
            "DOCUMENT_REMOTE_RELATIONS",
            "DOCUMENT_RELATION_MODEL",
            "DOCUMENT_RERANKER",
        ):
            self.assertNotIn("SCRIBE_" + field, environment)

    def test_nuxt_dev_installs_at_the_workspace_root_before_starting_dashboard(
        self,
    ) -> None:
        studio = mapping(services("nuxt-dev.yaml")["studio"])
        self.assertEqual(studio["working_dir"], "/workspace")
        command = strings(studio["command"])
        self.assertIn("pnpm install --frozen-lockfile &&", command[-1])
        self.assertIn(
            "pnpm --dir dashboard dev --host 127.0.0.1 --port 3000",
            command[-1],
        )
        self.assertIn("../../front:/workspace", sequence(studio["volumes"]))

    def test_sso_admin_endpoints_are_private_and_secrets_are_required(
        self,
    ) -> None:
        auth = services("auth.yaml")
        for name in ("hydra", "polis"):
            service = mapping(auth[name])
            self.assertNotIn("ports", service)
            self.assertEqual(service["network_mode"], "service:api-proxy")
        hydra = mapping(mapping(auth["hydra"])["environment"])
        self.assertEqual(hydra["STRATEGIES_ACCESS_TOKEN"], "jwt")
        self.assertIn("?", str(hydra["SECRETS_SYSTEM"]))

    def test_sso_telemetry_uses_native_otlp_without_retaining_login_payloads(
        self,
    ) -> None:
        auth = services("auth.yaml")
        hydra = mapping(mapping(auth["hydra"])["environment"])
        self.assertEqual(hydra["TRACING_PROVIDER"], "otel")
        self.assertEqual(
            hydra.get("TRACING_PROVIDERS_OTLP_SERVER_URL"),
            "otel-collector:4318",
        )
        self.assertEqual(hydra.get("TRACING_PROVIDERS_OTLP_INSECURE"), "true")
        polis = mapping(mapping(auth["polis"])["environment"])
        self.assertEqual(polis.get("SSO_TRACES_DISABLE"), "true")

    def test_proxy_requires_existing_identity_and_configuration_files(
        self,
    ) -> None:
        proxy = mapping(services("proxy.yaml")["api-proxy"])
        mounts = records(proxy["volumes"])
        self.assertEqual(
            {mount["target"] for mount in mounts},
            {
                "/etc/envoy/envoy.yaml",
                "/etc/envoy/error-page.lua",
                "/etc/envoy/identity/ca.pem",
                "/etc/envoy/identity/cert.pem",
                "/etc/envoy/identity/key.pem",
                "/etc/envoy/public/cert.pem",
                "/etc/envoy/public/key.pem",
            },
        )
        for mount in mounts:
            with self.subTest(target=mount["target"]):
                self.assertEqual(mount["type"], "bind")
                self.assertIs(mount["read_only"], True)
                self.assertIs(mapping(mount["bind"])["create_host_path"], False)

    def test_postgres_readiness_requires_the_final_tcp_server(self) -> None:
        postgres = mapping(services("database.yaml")["postgres"])
        self.assertTrue(postgres["init"])
        command = strings(postgres["command"])
        self.assertIn("listen_addresses=*", command)
        self.assertIn(
            "shared_preload_libraries=timescaledb,age,pg_cron,pg_stat_statements,pg_wait_sampling,pg_textsearch",
            command,
        )
        self.assertIn(
            "--host=127.0.0.1",
            " ".join(strings(mapping(postgres["healthcheck"])["test"])),
        )

    def test_s3_events_are_not_delayed_by_batching(self) -> None:
        storage = mapping(services("s3.yaml")["rustfs"])
        self.assertEqual(
            mapping(storage["environment"])[
                "RUSTFS_NOTIFY_WEBHOOK_ENDPOINT_PRIMARY"
            ],
            "http://s3-notifications:4195/events",
        )
        relay = mapping(services("s3.yaml")["s3-notifications"])
        self.assertNotIn("ports", relay)
        self.assertEqual(
            mapping(storage["environment"])["RUSTFS_OUTBOUND_ALLOW_ORIGINS"],
            "http://s3-notifications:4195",
        )
        config = load_yaml(ROOT / "s3-notifications.yaml")
        output = mapping(mapping(config["output"])["kafka_franz"])
        self.assertEqual(output["seed_brokers"], ["redpanda:9092"])
        self.assertEqual(output["topic"], "s3-notification")
        self.assertEqual(
            mapping(storage["environment"])[
                "RUSTFS_NOTIFY_WEBHOOK_QUEUE_DIR_PRIMARY"
            ],
            "/data/.rustfs.sys/notification-queue",
        )

    def test_default_images_select_the_host_architecture(self) -> None:
        for filename, name in (
            ("streaming.yaml", "intake"),
            ("streaming.yaml", "registry"),
            ("dashboard.yaml", "gateway"),
        ):
            self.assertNotIn("platform", mapping(services(filename)[name]))

    def test_gateway_waits_for_the_canonical_authorization_schema(self) -> None:
        dependencies = mapping(
            mapping(services("dashboard.yaml")["gateway"])["depends_on"]
        )
        self.assertEqual(
            mapping(dependencies["spicedb-schema"])["condition"],
            "service_completed_successfully",
        )

    def test_studio_defaults_use_encrypted_api_connections(self) -> None:
        source = (
            ROOT.parent.parent / "front/dashboard/apollo/default.ts"
        ).read_text()
        self.assertIn('httpEndpoint: "/graphql"', source)
        self.assertIn('wsEndpoint: "/graphql"', source)
        self.assertIn('credentials: "same-origin"', source)
        self.assertNotIn('"http://localhost:8080/graphql"', source)

    def test_application_apis_share_only_their_proxy_namespace(self) -> None:
        for filename, service in (
            ("dashboard.yaml", "gateway"),
            ("streaming.yaml", "registry"),
            ("streaming.yaml", "intake"),
            ("streaming.yaml", "vision"),
        ):
            application = mapping(services(filename)[service])
            self.assertEqual(application["network_mode"], "service:api-proxy")
            self.assertNotIn("ports", application)
        gateway = mapping(services("dashboard.yaml")["gateway"])
        self.assertFalse(
            any(
                "KEY_PEM" in key or key.startswith("JWT_")
                for key in mapping(gateway["environment"])
            )
        )

    def test_artifact_consumers_wait_only_for_registry(self) -> None:
        """Keeps lakeFS and S3 topology private to the Registry service."""
        for filename, service in (
            ("streaming.yaml", "intake"),
            ("streaming.yaml", "vision"),
            ("dashboard.yaml", "gateway"),
        ):
            dependencies = mapping(
                mapping(services(filename)[service])["depends_on"]
            )
            self.assertEqual(
                mapping(dependencies["registry"])["condition"],
                "service_started",
            )
            self.assertNotIn("lakefs", dependencies)

    def test_registry_alone_receives_lakefs_credentials(self) -> None:
        registry = mapping(services("streaming.yaml")["registry"])
        environment = mapping(registry["environment"])
        self.assertIn("LAKEFS_ACCESS_KEY_ID", environment)
        self.assertIn("LAKEFS_SECRET_ACCESS_KEY", environment)
        self.assertEqual(
            environment["REGISTRY_CONFIG_PATH"], "/connectors.yaml"
        )
        self.assertNotIn("REGISTRY_S3_ENDPOINT", environment)
        self.assertIn(
            "${GALADRIL_CONNECTORS_PATH:-./connectors.yaml}:/connectors.yaml:ro",
            sequence(registry["volumes"]),
        )
        self.assertEqual(
            environment["REGISTRY_STORAGE_NAMESPACE"], "s3://lake/"
        )
        for filename, service in (
            ("streaming.yaml", "intake"),
            ("streaming.yaml", "vision"),
            ("dashboard.yaml", "gateway"),
        ):
            consumer = mapping(services(filename)[service])
            consumer_environment = mapping(consumer["environment"])
            self.assertFalse(
                any(key.startswith("LAKEFS_") for key in consumer_environment)
            )
            self.assertFalse(
                any(
                    key.startswith("REGISTRY_S3_")
                    for key in consumer_environment
                )
            )

    def test_lakefs_uses_s3_as_its_physical_store(self) -> None:
        lakefs = mapping(services("s3.yaml")["lakefs"])
        environment = mapping(lakefs["environment"])
        self.assertEqual(environment["LAKEFS_BLOCKSTORE_TYPE"], "s3")
        self.assertEqual(
            environment["LAKEFS_BLOCKSTORE_S3_ENDPOINT"],
            "http://rustfs:9000",
        )
        self.assertEqual(
            lakefs["image"], "${LAKEFS_IMAGE:-treeverse/lakefs:1.88.0}"
        )

    def test_tempo_configuration_matches_version_three(self) -> None:
        """Rejects configuration blocks removed by the pinned Tempo image."""
        tempo = load_yaml(OBSERVABILITY_ROOT / "tempo.yaml")
        self.assertNotIn("ingester", tempo)
        self.assertNotIn("compactor", tempo)
        overrides = mapping(tempo["overrides"])
        defaults = mapping(overrides["defaults"])
        self.assertEqual(
            mapping(defaults["compaction"])["block_retention"], "24h"
        )

    def test_rustfs_uses_pinned_available_images(self) -> None:
        """Prevents deployments from depending on removed or mutable images."""
        minio = mapping(services("s3.yaml")["rustfs"])
        minio_init = mapping(services("s3.yaml")["rustfs-init"])
        self.assertEqual(
            minio["image"],
            "${RUSTFS_IMAGE:-rustfs/rustfs:1.0.1@"
            "sha256:1803faef57627e2d9c2e7d89d655d712ddded5389040054987163043fecb6a3c}",
        )
        self.assertEqual(
            minio_init["image"],
            "${MINIO_CLIENT_IMAGE:-bitnamilegacy/minio-client:2025.7.21-debian-12-r3@"
            "sha256:73bd39f7899a0cef12b8dd5df13aa93a3ed1aaa44236542442e9ac76819ac158}",
        )
        self.assertEqual(
            minio["command"],
            ["rustfs", "/data"],
        )
        self.assertIn(
            "rustfs-data:/data",
            sequence(minio["volumes"]),
        )

    def test_vision_discovers_pipelines_without_placeholder_tenants(
        self,
    ) -> None:
        vision = mapping(services("streaming.yaml")["vision"])
        command = strings(vision["command"])
        self.assertNotIn("--pipeline-config", command)
        environment = mapping(vision["environment"])
        self.assertNotIn("VISION_TENANT_ID", environment)
        self.assertNotIn("VISION_PIPELINE_ID", environment)
        self.assertNotIn("VISION_TENANT_IDS", environment)

    def test_services_mount_one_trusted_connector_file(self) -> None:
        gateway = mapping(services("dashboard.yaml")["gateway"])
        self.assertIn(
            "${GALADRIL_CONNECTORS_PATH:-./connectors.yaml}:/connectors.yaml:ro",
            sequence(gateway["volumes"]),
        )
        intake = mapping(services("streaming.yaml")["intake"])
        mounts = records(intake["volumes"])
        self.assertEqual(
            {entry["target"] for entry in mounts},
            {
                "/run/ingestion-secrets/intake-key",
                "/run/ingestion-delivery/kafka-key",
                "/connectors.yaml",
                "/schemas/avro",
            },
        )
        for mount in mounts:
            self.assertTrue(mount["read_only"])
            self.assertFalse(mapping(mount["bind"])["create_host_path"])
            if mount["target"] == "/connectors.yaml":
                self.assertEqual(
                    mount["source"],
                    "${GALADRIL_INTAKE_CONNECTORS_PATH:-./intake.yaml}",
                )
        profile = load_yaml(ROOT / "intake.yaml")
        self.assertEqual(set(profile), {"registry", "connectors"})
        settings = mapping(profile["connectors"])
        self.assertEqual(set(settings), {"s3", "kafka"})
        shared = mapping(load_yaml(ROOT / "connectors.yaml")["connectors"])
        self.assertEqual(settings["kafka"], shared["kafka"])
        self.assertEqual(
            mapping(settings["kafka"])["consumer_group"], "galadril-pipeline"
        )
        self.assertEqual(
            mapping(settings["s3"])["bucket_notifications"], "s3-notification"
        )


if __name__ == "__main__":
    unittest.main()
