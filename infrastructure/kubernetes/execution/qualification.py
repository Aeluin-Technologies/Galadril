"""Qualify the private RPC using a disposable cluster without user credentials."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from infrastructure.kubernetes.cluster import isolated_cluster, run

ROOT = Path(__file__).absolute().parent
TOOLS = ROOT.parent / "bin"
POD = "pod/execution-qualification"


def kubectl(*args: str) -> str:
    """Operate only on the test-owned kubeconfig."""
    return run([str(TOOLS / "kubectl"), *args], timeout=240)


def qualify() -> None:
    """Require the actual client to finish successfully inside the test pod."""
    context = kubectl("config", "current-context").strip()
    if not context.startswith("k3d-galadril-test-"):
        raise RuntimeError("Unexpected qualification context")
    run(
        [
            str(TOOLS / "k3d"),
            "image",
            "import",
            "local/execution:qualification",
            "--cluster",
            context.removeprefix("k3d-"),
            "--mode",
            "direct",
        ]
    )
    kubectl("apply", "-f", str(ROOT / "qualification.yaml"))
    try:
        kubectl(
            "wait",
            POD,
            "--timeout=180s",
            '--for=jsonpath={.status.containerStatuses[?(@.name=="client")].state.terminated.exitCode}=0',
        )
    except subprocess.SubprocessError:
        print(kubectl("describe", POD)[-2600:])
        for role in ("prepare", "slot", "control", "client"):
            print(
                run(
                    [
                        str(TOOLS / "kubectl"),
                        "logs",
                        POD,
                        "-c",
                        role,
                        "--tail=6",
                    ],
                    check=False,
                    timeout=10,
                )[-480:]
            )
        raise


def main() -> None:
    """Load local OCI layers into one disposable k3s node."""
    subprocess.run(
        ["bash", sys.argv[1]], check=True, timeout=180, capture_output=True
    )
    with tempfile.TemporaryDirectory() as directory:
        state = Path(directory)
        os.environ["KUBECONFIG"] = str(state / "kubeconfig")
        os.environ["PATH"] = (
            str(TOOLS) + os.pathsep + os.environ.get("PATH", "")
        )
        with isolated_cluster(TOOLS, state):
            qualify()


if __name__ == "__main__":
    main()
