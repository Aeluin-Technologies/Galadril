"""Exercise reader fixture transitions only. No service authority is tested."""

import asyncio
import json
import sys
from collections import Counter
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import pytest
import test_study_reader as probe
from clients import ONTOLOGY_ID, TENANT_ID, UPLOADER_ID, RelationshipSpec
from study_evidence import STUDY_QUERY, study_definition

_ADMIN = RelationshipSpec(
    "tenant", TENANT_ID, "administrator", "user", UPLOADER_ID
)
_OWNER = RelationshipSpec("gol_resource", "one", "owner", "user", UPLOADER_ID)
_READER = RelationshipSpec(
    "gol_resource", "one", "readers", "user", UPLOADER_ID
)
_INITIAL = {_OWNER, _ADMIN}


@dataclass(frozen=True)
class _Principal:
    sub: str = UPLOADER_ID
    tenant_id: str = TENANT_ID


@dataclass(frozen=True)
class _Origin:
    source: str = f"raw:{TENANT_ID}/input"


class _Fixture:
    """Track local relationships independently of the scenario's controls."""

    uploader_token = "fixture"

    def __init__(self, fail_at: int) -> None:
        self.checks: Counter[int] = Counter()
        self.edges: set[RelationshipSpec] = _INITIAL.copy()
        self.changes: list[tuple[str, RelationshipSpec]] = []
        self.reads: list[tuple[int, bool]] = []
        self.fail_at: int = fail_at
        self.spicedb: _Fixture = self
        self.gateway: _Fixture = self

    def _record(self, action: str, edge: RelationshipSpec) -> None:
        self.changes.append((action, edge))
        if len(self.changes) == self.fail_at:
            raise ConnectionError("Lost acknowledgement")

    async def touch(self, edge: RelationshipSpec) -> None:
        """Apply a grant before signalling a possible transport failure."""
        self.edges.add(edge)
        self._record("+", edge)

    async def delete(self, edge: RelationshipSpec) -> None:
        """Apply an idempotent withdrawal before acknowledgement."""
        self.edges.discard(edge)
        self._record("-", edge)

    async def allowed(
        self,
        *,
        resource_type: str,
        resource_id: str,
        permission: str,
        user_id: str,
    ) -> bool:
        """Model only the disposable principal and its three mutable edges."""
        self.checks[len(self.changes)] += 1
        assert user_id == UPLOADER_ID
        if permission in {"member", "manage"}:
            assert (resource_type, resource_id) == ("tenant", TENANT_ID)
            return permission == "member" or _ADMIN in self.edges
        if permission == "view":
            return (resource_type, resource_id) in {
                ("entity_state", f"{TENANT_ID}/entity"),
                ("raw", f"{TENANT_ID}/input"),
            }
        if permission == "describe":
            schema = "-".join(
                item.encode().hex()
                for item in (TENANT_ID, ONTOLOGY_ID, "CausalRun", "__schema")
            )
            return (resource_type, resource_id) == ("gol_resource", schema)
        assert (resource_type, resource_id) == ("gol_resource", "one")
        readable = bool(self.edges & {_OWNER, _READER})
        return {
            "owner": _OWNER in self.edges,
            "write": _OWNER in self.edges,
            "readers": _READER in self.edges,
            "read": readable,
            "transfer": readable,
        }[permission]

    async def request(
        self, token: str, query: str, variables: dict[str, str]
    ) -> httpx.Response:
        """Serve the synthetic projection only under a current reader or owner edge."""
        assert token == self.uploader_token and query == STUDY_QUERY
        known = "known" in variables
        expected = {"definition": study_definition("entity", "run")}
        if known:
            expected["known"] = json.dumps({"study": "watermark"})
        assert variables == expected
        self.reads.append((len(self.changes), known))
        if self.edges.isdisjoint({_OWNER, _READER}):
            error = {
                "path": ["analyticalSnapshot"],
                "extensions": {"code": "FORBIDDEN"},
            }
            return httpx.Response(200, json={"errors": [error]})
        study = {
            "snapshot": "watermark",
            "rows": [{"run": "run"}],
            "ids": ["entity"],
        }
        page = {
            "snapshot": "page",
            "sources": {} if known else {"study": study},
        }
        return httpx.Response(
            200, json={"data": {"analyticalSnapshot": json.dumps(page)}}
        )


@pytest.mark.parametrize("fail_at", range(6))
def test_reader_transitions(
    monkeypatch: pytest.MonkeyPatch,
    fail_at: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Check all reads and rollback after each possibly committed mutation."""
    state = _Fixture(fail_at)

    @asynccontextmanager
    async def scenario() -> AsyncGenerator[_Fixture]:
        yield state

    async def trial(actor: _Fixture) -> tuple[_Origin, str, str]:
        assert actor is state
        return _Origin(), "entity", "run"

    async def instance(origin: _Origin, entity: str, run: str) -> str:
        assert (origin, entity, run) == (_Origin(), "entity", "run")
        return "one"

    def claims(token: str) -> _Principal:
        assert token == state.uploader_token
        return _Principal()

    monkeypatch.setattr(probe, "gateway_scenario", scenario)
    monkeypatch.setattr(probe, "run_adjusted_study", trial)
    monkeypatch.setattr(probe, "_exact_instance", instance)
    monkeypatch.setattr(probe, "token_claims", claims)
    exercise = probe.test_member_loses_read_on_selected_study()
    if fail_at:
        with pytest.raises(ConnectionError, match="Lost acknowledgement"):
            asyncio.run(exercise)
    else:
        asyncio.run(exercise)
    _ = capsys.readouterr()
    assert state.edges == _INITIAL
    actions = [
        ("-", _ADMIN),
        ("+", _READER),
        ("-", _OWNER),
        ("-", _READER),
        ("+", _READER),
    ]
    cleanup = [("+", _OWNER), ("-", _READER), ("+", _ADMIN)]
    assert (
        state.changes
        == actions[: fail_at or 5] + cleanup[-min(fail_at or 5, 3) :]
    )
    phases = [phase for phase in (1, 3, 4, 5, 8) if phase < (fail_at or 9)]
    assert state.reads == [(0, False)] + [
        (phase, known) for phase in phases for known in (False, True)
    ]
    # Each control verifies ten rights. Both denials recheck effective read.
    assert state.checks == {
        phase: 12 if phase == 4 else 10 for phase in [0, *phases]
    }


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
