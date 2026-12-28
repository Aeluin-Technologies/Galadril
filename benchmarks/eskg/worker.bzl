"""Execution properties for isolated public-data inventory and controls."""

LINUX_IMAGE = "docker://gcr.io/flame-public/rbe-ubuntu22-04@sha256:c5bd51bd7e4a40cdd8bce5a7afb8f292a02c395b7a7c0e82e1ad745cb665f9c0"

PUBLIC_WORKER = {
    "test.EstimatedFreeDiskBytes": "30GB",
    "test.container-image": LINUX_IMAGE,
    "test.network": "external",
    "test.workload-isolation-type": "firecracker",
}
