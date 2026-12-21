"""Convenience multirun entrypoints."""

load("@rules_multirun//:defs.bzl", "multirun")

def define_multirun():
    """Defines multirun entrypoints for local dev orchestration."""
    multirun(
        name = "all",
        commands = [
            "//services/gateway:gateway",
            "//services/intake/runtime:jvm",
        ],
        jobs = 0,
    )

    multirun(
        name = "push",
        commands = [
            "//database:push",
            "//services/gateway:push",
            "//services/intake/runtime:push_jvm",
            "//services/intake/runtime:push_native",
            "//services/registry:push",
            "//services/mcp:push",
            "//services/document-compiler:push",
            "//services/document-compiler:push_worker",
            "//machine-learning/scribe/python/galadril_scribe:push",
            "//machine-learning/scribe/python/galadril_sandbox:push_service",
            "//machine-learning/scribe/python/galadril_sandbox:push_worker",
            "//platform/vision/rust:push_ingress",
            "//platform/vision/rust:push_local",
            "//platform/vision/src/galadril_vision/connectors/authz:push_relay",
            "//platform/vision/src/galadril_vision/connectors/postgres:push_database_admin",
            "//front/dashboard:image_push",
        ],
        # Serialize uploads to stay within the shared GHCR request budget.
        jobs = 1,
    )
