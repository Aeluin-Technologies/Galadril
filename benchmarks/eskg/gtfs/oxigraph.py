"""Checked native SPARQL adapter for the isolated public benchmark test."""

import importlib
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns
from typing import Protocol, runtime_checkable
from zipfile import ZipFile

from eskg.gtfs.inventory import wheel
from eskg.gtfs.materialize import Rule
from eskg.gtfs.queries import SolutionBag


class Term(Protocol):
    """The lexical value is distinct from the N-Triples string representation."""

    @property
    def value(self) -> str: ...


class Solutions(Protocol):
    """The locked query set consists of SELECT statements only."""

    @property
    def variables(self) -> list[Term]: ...

    def __iter__(self) -> Iterator[tuple[Term | None, ...]]: ...


class Store(Protocol):
    """Narrow PyOxigraph interface for immutable local RDF documents."""

    def load(self, *, path: str) -> None: ...

    def bulk_load(self, *, path: str) -> None: ...

    def query(self, query: str) -> Solutions: ...

    def __len__(self) -> int: ...


@runtime_checkable
class Library(Protocol):
    """Native store factory authenticated by the pinned wheel adapter."""

    def Store(self, path: str | None = None) -> Store: ...


def engine(root: Path) -> Library:
    """Load only the pinned native extension, explicitly excluding wheel scripts."""
    if sys.version_info[:2] != (3, 13) or "pyoxigraph" in sys.modules:
        raise RuntimeError("Unexpected Python environment")
    archive = wheel(root)
    with ZipFile(archive) as package:
        libraries = [
            item for item in package.infolist() if item.filename.endswith(".so")
        ]
        if len(libraries) != 1 or libraries[0].file_size > 64 << 20:
            raise ValueError("Unexpected Oxigraph wheel layout")
        extension = root / "pyoxigraph.so"
        extension.write_bytes(package.read(libraries[0]))
    archive.unlink()
    sys.path.insert(0, str(root))
    try:
        library = importlib.import_module("pyoxigraph")
    finally:
        sys.path.pop(0)
    if library.__file__ != str(extension) or not isinstance(library, Library):
        raise RuntimeError("Unexpected Oxigraph module")
    return library


_RULES = """
PREFIX rr: <http://www.w3.org/ns/r2rml#>
PREFIX rml: <http://semweb.mmlab.be/ns/rml#>
SELECT ?map ?src ?subject ?p ?ref ?type ?dt ?const ?template ?target ?child ?parent
WHERE {
  ?map a rr:TriplesMap ;
    rml:logicalSource/rml:source ?src ;
    rr:subjectMap/rr:template ?subject ;
    rr:predicateObjectMap ?pair .
  ?pair rr:predicateMap/rr:constant ?p ; rr:objectMap ?object .
  OPTIONAL { ?object rml:reference ?ref }
  OPTIONAL { ?object rr:termType ?type }
  OPTIONAL { ?object rr:datatype ?dt }
  OPTIONAL { ?object rr:constant ?const }
  OPTIONAL { ?object rr:template ?template }
  OPTIONAL {
    ?object rr:parentTriplesMap ?target ; rr:joinCondition ?join .
    ?join rr:child ?child ; rr:parent ?parent .
  }
}
ORDER BY ?map ?p ?target
"""


def rules(
    store: Store, path: Path, *, relational: bool = False
) -> tuple[Rule, ...]:
    """Compile the pinned mapping using a separate, read-only RDF store."""
    store.load(path=str(path))
    compiled: list[Rule] = []
    query = (
        _RULES.replace("rml:source ?src", "rml:query ?src")
        if relational
        else _RULES
    )
    for row in store.query(query):
        (
            mid,
            src,
            subject,
            predicate,
            ref,
            kind,
            dt,
            const,
            template,
            target,
            child,
            parent,
        ) = row
        if mid is None or src is None or subject is None or predicate is None:
            raise ValueError("Incomplete RML mapping")
        compiled.append(
            Rule(
                table=src.value.removeprefix("SELECT * FROM ")
                if relational
                else Path(src.value).stem,
                subject=subject.value,
                predicate=str(predicate),
                reference=ref.value if ref else "",
                iri=kind is not None
                and kind.value == "http://www.w3.org/ns/r2rml#IRI",
                datatype=str(dt) if dt else "",
                constant=str(const) if const else "",
                template=template.value if template else "",
                target=target.value if target else "",
                child=child.value if child else "",
                parent=parent.value if parent else "",
                map_id=mid.value,
            )
        )
    if len(compiled) != 86 or len({m.map_id for m in compiled}) != 13:
        raise ValueError(f"Unexpected RML cardinality {len(compiled)}")
    return tuple(compiled)


@dataclass(frozen=True, slots=True)
class Answer:
    """Commit to SELECT solution multiplicities and retain actual order separately."""

    query_sha256: str
    variables: tuple[str, ...]
    rows: int
    bag_sha256: str
    ordered_sha256: str
    initial_ns: int | None
    wall_ns: int

    def fields(self) -> dict[str, object]:
        """Expose the exact typed query evidence fields for JSON output."""
        return {
            "query_sha256": self.query_sha256,
            "variables": self.variables,
            "rows": self.rows,
            "bag_sha256": self.bag_sha256,
            "ordered_sha256": self.ordered_sha256,
            "initial_ns": self.initial_ns,
            "wall_ns": self.wall_ns,
        }


def execute(store: Store, query: str, scratch: Path | None = None) -> Answer:
    """Measure until complete client enumeration, retaining unbound columns."""
    initial: int | None = None
    order = sha256()
    start = perf_counter_ns()
    result = store.query(query)
    names = tuple(term.value for term in result.variables)
    with SolutionBag(scratch) as bag:
        for row in result:
            if initial is None:
                initial = perf_counter_ns() - start
            terms = [None if term is None else str(term) for term in row]
            encoded = json.dumps(terms, separators=(",", ":")).encode()
            bag.add(encoded)
            order.update(encoded + b"\n")
        elapsed = perf_counter_ns() - start
        return Answer(
            sha256(query.encode()).hexdigest(),
            names,
            bag.count,
            bag.digest(),
            order.hexdigest(),
            initial,
            elapsed,
        )
