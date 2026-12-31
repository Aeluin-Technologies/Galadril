"""Manual custody gate for the two historical studies. Never grades a live study."""

from hashlib import sha256
from json import dumps
from os import environ
from pathlib import Path
from resource import RUSAGE_SELF, getrusage

from amarth.reassessment.authority import Scope
from amarth.trials.plots import pairs
from pydantic import TypeAdapter
from verification.accounting import Study, audit

_OATS = "b8947828cd4afcb99bd00baac290142f399fb8f13c9494953f042af813bfca83"


def _wear_digest() -> str:
    """Read the fixed hash from the custodian's separately recorded commitment."""
    return (
        Path(__file__)
        .with_name("wear.digest")
        .read_text(encoding="ascii")
        .strip()
    )


def _file(name: str, expected: str) -> bytes:
    raw = Path(__file__).with_name(name).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Source digest mismatch")
    return raw


def _oats() -> tuple[int, ...]:
    """Recover quarter-pound differences from the established plot reader."""
    readings = pairs(_file("oats.input", _OATS))
    ticks = tuple(4 * (row.treated - row.control) for row in readings)
    if len(ticks) != 18 or any(not v.is_integer() for v in ticks):
        raise ValueError("Unrepresentable grain difference")
    return tuple(int(v) for v in ticks)


def _wear(digest: str) -> tuple[int, ...]:
    """Accept only the frozen source conversion to exact tenths."""
    raw = _file("wear.input", digest)
    ticks = TypeAdapter(tuple[int, ...]).validate_json(raw, strict=True)
    if len(ticks) != 10:
        raise ValueError("Incomplete paired wear trial")
    return ticks


def main() -> None:
    """Preserve both complete reports even when the savings criterion fails."""
    result: dict[str, object] = {}
    wear_digest = _wear_digest()
    for name, digest, values in (
        ("wear", wear_digest, _wear(wear_digest)),
        ("oats", _OATS, _oats()),
    ):
        # Keep the original file commitment on the custodian side. A blinded
        # cut identifies this study and roster but cannot attest its signs.
        blinded = dumps(
            (name, tuple(map(abs, values))), separators=(",", ":")
        ).encode()
        snapshot = sha256(blinded).hexdigest()
        scope = Scope("public-fixture", name, "paired-sharp-null", 1, snapshot)
        result[name] = {"custody": digest, **audit(Study(scope, values))}
    result["peak_kib"] = getrusage(RUSAGE_SELF).ru_maxrss
    output = Path(environ["TEST_UNDECLARED_OUTPUTS_DIR"]) / "verification.json"
    output.write_text(dumps(result, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
