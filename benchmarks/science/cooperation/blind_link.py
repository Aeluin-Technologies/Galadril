"""Link one previously disclosed cohort without opening its responses."""

import json
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from eskg.capacity.resources import sample
from science.cooperation.blind_worker import freeze_frames
from science.cooperation.separation import encode_scores, projections
from science.cooperation.staging import read_input, verify_link
from science.evidence import output_directory, publish

_COHORTS = {
    "09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184": (
        100,
        "8cab99feef172e0ff0bbe62c4e8206dc3a671dbecc0234e2890a17a7a216c72b",
        "1a70729848c44f29f2c8b29e0aae2d57b570e4015c8c64f1dfee26386c16c9ba",
        "c4f7ad59511c4ee5ef1fe264057d58108a6c3fd883f2265ea037e8f5f2ab1975",
    ),
    "e51beb6b45f34943f2ad8dd076cca0c0850982391987f5e82579bbe622de53f5": (
        200,
        "d3b371c2728b6b20fec8a2f0ef4866659dcb1eefbfd4c9ab7286b20f04597fab",
        "347849c024643a3ef8aa6d11d7f2542846b0b9d1d6b89b6760a45f39d2504278",
        "79014f478263b6bd7907c286910935fba2e33ed51648c39b673e00d68073cbe8",
    ),
}


def main() -> None:
    """Verify the original blind roster and preserve the complete score record.

    Raises:
        ValueError: Unregistered cohort, projection or incomplete score roster.
        OSError: A source, receipt, worker or output could not be opened.
        subprocess.SubprocessError: The original worker failed or timed out.
    """
    start = perf_counter_ns()
    before = sample()
    raw = read_input("link", Path("benchmarks/science"))
    digest = sha256(raw).hexdigest()
    if digest not in _COHORTS:
        raise ValueError("Unregistered blind cohort")
    count, receipts, wires, expected = _COHORTS[digest]
    frames = projections(raw, count, digest)
    blocks, views = freeze_frames(frames)
    scores = encode_scores(tuple(b.source for b in blocks), views)
    verify_link(
        output_directory(),
        {
            "model.json": "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956",
            "flat.json": "8d595a6eee455eeb7a467525b2202f08c502c99cb34dc16dc01154ebe7ea1422",
            "projected.jsonl": digest,
            "receipts.jsonl": receipts,
            "wires.bin": wires,
        },
    )
    if sha256(scores).hexdigest() != expected:
        raise ValueError("Changed blind selectors")
    publish("scores.jsonl", scores)
    record = {
        "phase": "link",
        "count": len(frames),
        "frames": digest,
        "scores": sha256(scores).hexdigest(),
        "elapsed_ns": perf_counter_ns() - start,
        "before": before,
        "after": sample(),
    }
    publish("stage.json", json.dumps(record, allow_nan=False).encode())


if __name__ == "__main__":
    main()
