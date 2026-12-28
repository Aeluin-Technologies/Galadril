"""Catalogue evidence from https://zenodo.org/api/records/10171157 (IncRML 1.0.0)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Artifact:
    """One public archive with its exact published byte count and checksum."""

    size: int
    md5: str


@dataclass(frozen=True, slots=True)
class Series:
    """Pair of benchmark inputs, not an assumption about change semantics."""

    prefix: str
    count: int
    all_versions: Artifact
    changes: Artifact

    def files(self) -> tuple[tuple[str, Artifact], ...]:
        """Resolve constant release keys without any caller-provided origin."""
        return (
            (f"{self.prefix}-ALL.tar.xz", self.all_versions),
            (f"{self.prefix}-CHANGE.tar.xz", self.changes),
        )


SERIES = (
    Series(
        "BlueBike",
        1440,
        Artifact(6656404, "f774bfdb7d016c17d6498fe0fe6cf6b5"),
        Artifact(6073076, "660408af6f1201cf5f1c87e7b2a9d3fd"),
    ),
    Series(
        "VVC",
        28761,
        Artifact(6374462876, "1b45aa95b9a848f1609cda97a8d06bdb"),
        Artifact(487296924, "fcc02bf9f86eb4042a153e91dd04a885"),
    ),
    Series(
        "KMI",
        144,
        Artifact(9544827740, "c9e3118d9e3c51451b85025399a73f92"),
        Artifact(1242745816, "a51c12604b26689daa63d69d2e7ce39a"),
    ),
    Series(
        "NMBS",
        7,
        Artifact(110161204, "9b5002dbfd12ef08580298b6c004d424"),
        Artifact(52045388, "fde3312fd1e08c46345f08086ee4f875"),
    ),
    Series(
        "GTFS-Scale-1",
        11,
        Artifact(16204636, "32901ea842dc07e2b7a39ef5cacc708c"),
        Artifact(3575156, "2248a7e03015b055749392bf287c7179"),
    ),
)
