"""Compare complete BuildBuddy outputs with the immutable pilot archives."""

from pathlib import Path

from science.evidence import create, publish
from science.pilot.diagnostics import describe, var_scores
from science.pilot.ledger import mismatches


def verify(package: Path) -> None:
    """Retain graded reports and fail once with all byte differences."""
    replay = package / "replay"
    expected = package / "results"
    streams = sorted(replay.glob("*.in")) + sorted(replay.glob("*.out"))
    smoke = sorted((replay / "frozen").glob("*.json"))
    with create("SHA256SUMS") as receipt:
        changes = mismatches(
            (expected / "SHA256SUMS").read_text(),
            streams,
            evidence=receipt,
        )
    with create("smoke.sha256") as receipt:
        changes.extend(
            mismatches(
                (package.parent / "river_eval/smoke.sha256").read_text(),
                smoke,
                evidence=receipt,
            )
        )
    for role in ("discovery", "expert", "autonomous", "river", "forecast"):
        result = expected / f"{role}.json"
        actual = replay / result.name
        payload = actual.read_bytes()
        publish(result.name, payload)
        if payload != result.read_bytes():
            changes.append(result.name)
    print(f"Compared {len(streams)} streams and {len(smoke)} river artifacts")
    aucs = var_scores(replay)
    print(f"VAR AUROC in frozen order {aucs}")
    if aucs != (0.25, 0.75, 0.375, 0.75):
        changes.append("VAR AUROC")
    if changes:
        describe(expected, replay)
        raise ValueError(f"Historical replay differs in {sorted(changes)}")


if __name__ == "__main__":
    verify(Path("benchmarks/science/pilot"))
