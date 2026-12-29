"""Fixed, nonrandom mechanism packets and exact population witnesses."""

from dataclasses import dataclass

from amarth.knowledge.records import Scope
from amarth.knowledge.reuse import Question

_MAIN = Scope(target="line", origin="lab", profile="pump")
_PATH = ((0, -1, 0), (-1, 0, -1), (0, -1, 0))
_COST = (("x", "m", 2), ("m", "y", 1))
CHAIN = Question(("x", "m", "y"), _PATH, _MAIN, _COST, 2)
SECOND = Question(
    ("x", "m", "y"),
    _PATH,
    Scope(target="spare", origin="bench", profile="pump"),
    _COST,
    2,
)
FORK = Question(
    ("x", "z", "m", "y"),
    ((0, -1, 0, -1), (-1, 0, 0, -1), (0, 0, 0, -1), (1, 1, 1, 0)),
    _MAIN,
    (("x", "z", 2),),
    2,
)

_EDGE = b"1\ta\tput\tedge\tx\tm\tlab\tpos\t1\t51\treview\n"
_LINK = b"1\tb\tput\trelation\tlab\tline\tpump\tpos\t1\t101\tasset\n"
_STABLE = b"1\tc\tput\tinvariant\tlab\tline\tm\tpos\t1\t101\tassay\n"
_RIVAL = b"1\td\tput\tcandidate\tm\tx\tlab\tpos\t1\t101\tproposal\n"
_LOCAL = b"1\te\tput\tedge\tm\ty\tline\tpos\t1\t101\tlocal\n"
_OTHER = b"1\tf\tput\tedge\tm\ty\tspare\tpos\t1\t101\tsecond\n"
_CHALLENGE = b"2\tg\tput\tedge\tm\ty\tline\tneg\t1\t101\tcounter\n"
_RETRACT = b"3\tg\tdrop\tedge\tm\ty\tline\tneg\t1\t101\twithdrawal\n"
_DROP = b"4\ta\tdrop\tedge\tx\tm\tlab\tpos\t1\t51\tretire\n"
_HINT = b"1\tg\tput\tcandidate\ty\tm\tline\tpos\t1\t101\tother\n"
_FULL = _EDGE + _LINK + _STABLE
_CROSS = (
    _EDGE.replace(b"\tx\tm\t", b"\tz\tx\t")
    + _LINK
    + _STABLE.replace(b"\tm\t", b"\tx\t")
)
_ZX = b"1\ta\tput\tedge\tz\tx\tline\tpos\t1\t101\tprior\n"


@dataclass(frozen=True)
class Packet:
    """A closed history, the applicable review register and its external oracle."""

    label: str
    question: Question
    body: bytes
    pins: bytes
    members: int
    truth: float
    cut: int = 1
    tick: int = 10
    denied: str = "none"

    def frame(self) -> bytes:
        """Bind knowledge time, effective time and current denial to the full batch."""
        return (
            f"{self.cut}\t{self.tick}\t{self.denied}\n".encode("ascii")
            + self.body
        )


def panels() -> tuple[Packet, ...]:
    """Return all fixed controls in a single declared order."""
    foreign = _FULL.replace(b"pump", b"valve")
    xz = _ZX.replace(b"\tz\tx\t", b"\tx\tz\t")
    return (
        Packet("candidate", CHAIN, _RIVAL, b"", 3, 0.25),
        Packet("partial", CHAIN, _LOCAL, _LOCAL, 2, 0.25),
        Packet("supported", CHAIN, _FULL + _RIVAL, _FULL, 1, 0.25),
        Packet("missing", CHAIN, _EDGE + _LINK, _EDGE + _LINK, 3, 0.25),
        Packet("foreign", CHAIN, foreign, foreign, 3, 0.25),
        Packet(
            "unstable",
            CHAIN,
            _FULL + _STABLE.replace(b"1\tc", b"1\th").replace(b"pos", b"neg"),
            _FULL,
            3,
            0.25,
        ),
        Packet("expiry", CHAIN, _FULL, _FULL, 3, 0.25, tick=51),
        Packet(
            "opposed",
            CHAIN,
            _FULL + _EDGE.replace(b"1\ta", b"1\th").replace(b"pos", b"neg"),
            _FULL,
            3,
            0.25,
        ),
        Packet(
            "replacement",
            CHAIN,
            _FULL
            + _EDGE.replace(b"1\ta", b"2\ta").replace(b"review", b"amend"),
            _FULL,
            3,
            0.25,
            cut=2,
        ),
        Packet("local_backdoor", FORK, _ZX, _ZX, 1, 1.0),
        Packet("local_mediator", FORK, xz, xz, 1, 2.0),
        Packet("valid_transfer", FORK, _CROSS, _CROSS, 1, 1.0),
        Packet("false_transfer", FORK, _CROSS, _CROSS, 1, 2.0),
    )


def revisions() -> tuple[Packet, ...]:
    """Read two object-specific views of one immutable changing history."""
    batch = _FULL + _RIVAL + _OTHER + _HINT + _CHALLENGE + _RETRACT + _DROP
    pins = _FULL + _OTHER
    return tuple(
        Packet(label, CHAIN, batch, pins, members, 0.25, cut=at, denied=denied)
        for label, at, members, denied in (
            ("before", 1, 1, "none"),
            ("challenge", 2, 3, "none"),
            ("restored", 3, 1, "none"),
            ("retired", 4, 3, "none"),
            ("revoked", 4, 0, "review"),
            ("regranted", 4, 3, "none"),
        )
    )
