"""Recheck one member's private Amarth result against live ESKG events.

The fixture owns the declared dependency map and instrument law. Both actions
mean local inspection by the same reader. No transfer or publication is made.
"""

import json
from collections.abc import Callable
from fractions import Fraction
from hashlib import sha256

import psycopg
import pytest
from amarth.knowledge.acquisition import Offer, Problem
from amarth.knowledge.investigation import (
    Answer,
    Baseline,
    Dependency,
    Menu,
    Retained,
    retain,
)
from amarth.reassessment.authority import Action, Evidence, Scope
from assertions import eventually, require_mapping, require_sequence
from clients import (
    OUTSIDER_ID,
    POSTGRES_DSN,
    TENANT_ID,
    RelationshipSpec,
    vision_database_ready,
)
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
    revoke_fixture_admin,
)

pytestmark = pytest.mark.anyio
_QUERY = """
query Events($terms:Boolean!, $answer:Boolean!) {
  base: searchEvents(eventType:"lineage_base", limit:10) { ...Event }
  terms: searchEvents(eventType:"lineage_terms", limit:10)
    @include(if:$terms) { ...Event }
  answer: searchEvents(eventType:"lineage_reading", limit:10)
    @include(if:$answer) { ...Event }
}
fragment Event on GlobalSearchHit { kind eventId eventType eventTimeMs payload }
"""
_LAW = "lineage_worlds"
_PRIOR = "lineage_prior"
_SENSOR = "lineage_sensor"
_TERMS = "lineage_offer"
_ROOT = "lineage_root"
_PARENT = "lineage_transformation"
_ANSWER = "lineage_answer"
_OTHER = "lineage_control"
_EVENTS = {
    _LAW: ("lineage_base", 1700000001, "binary_worlds_0_1_balanced"),
    _PRIOR: ("lineage_base", 1700000002, "prior_from_law_budget_1_100"),
    _SENSOR: ("lineage_terms", 1700000003, "rates_1_4_3_4"),
    _TERMS: ("lineage_terms", 1700000004, "sensor_cost_1_100"),
    _ROOT: ("lineage_reading", 1700000005, "positive"),
    _PARENT: ("lineage_reading", 1700000006, "detected"),
    _ANSWER: ("lineage_reading", 1700000007, "sensor_yes"),
    _OTHER: ("lineage_reading", 1700000008, "unrelated"),
}
_METHODS = {"amarth": _PRIOR, "eskg": _ANSWER}
_HALF = Fraction(1, 2)
_COST = Fraction(1, 100)
_OFFER = Offer("sensor", ("sensor",), _COST, (Fraction(1, 4), Fraction(3, 4)))


@pytest.fixture
def anyio_backend() -> str:
    """Keep the live clients on their owning asyncio loop."""
    return "asyncio"


def _digest(row: dict[str, object]) -> str:
    text = json.dumps((TENANT_ID, row), sort_keys=True, separators=(",", ":"))
    return sha256(text.encode()).hexdigest()


def _expected(key: str) -> str:
    kind, second, marker = _EVENTS[key]
    return _digest(
        {
            "kind": "event",
            "eventId": key,
            "eventType": kind,
            # GlobalSearchHit exposes milliseconds as GraphQL Float.
            "eventTimeMs": float(second * 1000),
            "payload": json.dumps({"marker": marker}, separators=(",", ":")),
        }
    )


_SCOPE = Scope(
    TENANT_ID,
    "lineage",
    "sensor",
    1,
    _digest({key: _expected(key) for key in _EVENTS if key != _OTHER}),
)
_BASE = Evidence(
    _SCOPE,
    "amarth",
    _expected(_PRIOR),
    frozenset({_expected(_LAW)}),
    frozenset(),
)
_CATALOGUE = Evidence(
    _SCOPE,
    "eskg",
    _expected(_TERMS),
    frozenset({_expected(_SENSOR)}),
    frozenset(),
)
_READING = Evidence(
    _SCOPE,
    "eskg",
    _expected(_ANSWER),
    frozenset({_expected(_ROOT)}),
    frozenset({_expected(_PARENT)}),
)


def _reader(key: str) -> RelationshipSpec:
    return RelationshipSpec(
        "event", f"{TENANT_ID}/{key}", "reader", "user", OUTSIDER_ID
    )


async def _view(scenario: GatewayScenario, key: str) -> bool:
    return await scenario.spicedb.allowed(
        resource_type="event",
        resource_id=_reader(key).resource_id,
        permission="view",
        user_id=OUTSIDER_ID,
    )


async def _seed(scenario: GatewayScenario) -> None:
    await scenario.environment.prepare_vision_database()
    await eventually(
        vision_database_ready, timeout_seconds=180, description="Vision schema"
    )
    await revoke_fixture_admin(scenario)
    assert not await scenario.spicedb.allowed(
        resource_type="tenant",
        resource_id=TENANT_ID,
        permission="manage",
        user_id=OUTSIDER_ID,
    )
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        for key, (kind, second, marker) in _EVENTS.items():
            await db.execute(
                """INSERT INTO eskg_events
                   (tenant_id,event_id,event_type,event_time,properties)
                   VALUES (%s,%s,%s,to_timestamp(%s),
                           jsonb_build_object('marker',%s::text))""",
                (TENANT_ID, key, kind, second, marker),
            )
            await scenario.spicedb.touch(
                RelationshipSpec(
                    "event",
                    _reader(key).resource_id,
                    "parent",
                    "tenant",
                    TENANT_ID,
                ),
                _reader(key),
            )


async def _cut(
    scenario: GatewayScenario, count: int
) -> dict[str, dict[str, object]]:
    # Resolve only the admitted prefix. A withdrawal cannot bring the
    # optional answer into an earlier page through limit-based backfill.
    result = await scenario.gateway.execute(
        scenario.outsider_token,
        _QUERY,
        {"terms": count >= 2, "answer": count == 3},
    )
    assert set(result) == set(("base", "terms", "answer")[:count])
    visible: dict[str, dict[str, object]] = {}
    for page in result.values():
        for item in require_sequence(page, "events"):
            row = require_mapping(item, "event")
            key = require_nonempty_string_field(row, "eventId")
            if key in visible or key not in _EVENTS:
                raise AssertionError("Unexpected event roster")
            visible[key] = row
    return visible


async def _in_worker[T](call: Callable[[], T]) -> T:
    """Run the synchronous domain after pytest has loaded its AnyIO plugin."""
    from anyio import to_thread

    return await to_thread.run_sync(call)


class _Reader:
    """Bridge the synchronous domain to one authenticated Gateway caller."""

    def __init__(self, scenario: GatewayScenario) -> None:
        from anyio import from_thread

        self._on_loop = from_thread.run
        self.scenario = scenario
        self.readings = 0
        self.rejections: list[frozenset[str]] = []

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        """Check terminal visibility for same-actor consultation only."""
        return (
            scope == _SCOPE
            and action in (Action.READ, Action.RELEASE)
            and method in _METHODS
            and self._on_loop(_view, self.scenario, _METHODS[method])
        )

    def permits_lineage(
        self, scope: Scope, dependencies: tuple[Dependency, ...], action: Action
    ) -> bool:
        """Check every digest and reference against one fresh Gateway request."""
        if scope != _SCOPE or action not in (Action.READ, Action.RELEASE):
            return False
        expected = (_BASE, _CATALOGUE, _READING)[: len(dependencies)]
        actual = {(d.method, d.digest, d.references) for d in dependencies}
        if len(actual) != len(dependencies) or actual != {
            (e.method, e.digest, e.roots | e.ancestors) for e in expected
        }:
            raise AssertionError("Incomplete domain lineage")
        page = self._on_loop(_cut, self.scenario, len(expected))
        visible = {_digest(row) for row in page.values()}
        required = {d.digest for d in dependencies}
        for dependency in dependencies:
            required.update(dependency.references)
        missing = frozenset(required - visible)
        if missing:
            self.rejections.append(missing)
        return not missing

    def initial(self, scope: Scope) -> Baseline:
        """Admit only the fixture's balanced prior on the exact cut."""
        assert scope == _SCOPE
        page = self._on_loop(_cut, self.scenario, 1)
        assert {_digest(row) for row in page.values()} == {
            _BASE.digest,
            *_BASE.roots,
        }
        return Baseline(
            Problem((_HALF, _HALF), (0, 1), (), _COST, ("law",)), _BASE
        )

    def describe(self, scope: Scope, method: str) -> Menu:
        """Offer a fixed experiment without reading its outcome."""
        assert scope == _SCOPE and method == "eskg"
        page = self._on_loop(_cut, self.scenario, 2)
        assert _digest(page[_SENSOR]) == _expected(_SENSOR)
        assert _digest(page[_TERMS]) == _expected(_TERMS)
        return Menu(scope, method, (_OFFER,), _CATALOGUE)

    def observe(self, scope: Scope, method: str, offer: Offer) -> Answer:
        """Read the projected marker, rejecting missing or altered events."""
        assert scope == _SCOPE and method == "eskg" and offer == _OFFER
        page = self._on_loop(_cut, self.scenario, 3)
        for key in (_ROOT, _PARENT, _ANSWER):
            if key not in page or _digest(page[key]) != _expected(key):
                raise PermissionError("Reading unavailable on this cut")
        self.readings += 1
        positive = page[_ANSWER]["payload"] == ('{"marker":"sensor_yes"}')
        return Answer(offer, positive, _READING)

    def analyze(self) -> Retained:
        """Recompute without reusing any previously released trace."""
        return retain(_SCOPE, ("eskg",), self, self)


async def _control(scenario: GatewayScenario, hidden: str | None) -> None:
    page = await _cut(scenario, 3)
    assert set(page) == set(_EVENTS) - {hidden}
    for key, row in page.items():
        assert _digest(row) == _expected(key)
    for key in _EVENTS:
        assert await _view(scenario, key) is (key != hidden)


async def _denied(result: Retained, *, invalidated: bool = False) -> None:
    reason = (
        "Invalidated investigation"
        if invalidated
        else "Investigation dependency denied"
    )
    with pytest.raises(PermissionError, match=f"^{reason}$"):
        await _in_worker(result.read)


async def test_live_investigation_lineage() -> None:
    """Lose a root, an intermediate and a catalogue input separately."""
    async with gateway_scenario() as scenario:
        await _seed(scenario)
        reader = _Reader(scenario)
        await _control(scenario, None)
        original = await _in_worker(reader.analyze)
        before = await _in_worker(original.read)
        assert before.final.probabilities == (Fraction(1, 4), Fraction(3, 4))
        assert before.final.spent == _COST and reader.readings == 1
        held = original
        expected: list[frozenset[str]] = []
        for key in (_OTHER, _ROOT, _PARENT, _SENSOR):
            grant = _reader(key)
            try:
                await scenario.spicedb.delete(grant)
                await _control(scenario, key)
                if key == _OTHER:
                    assert await _in_worker(held.read) == before
                else:
                    await _denied(held)
                    expected.append(frozenset({_expected(key)}))
                assert reader.rejections == expected
            finally:
                await scenario.spicedb.touch(grant)
            await _control(scenario, None)
            if key != _OTHER:
                await _denied(held, invalidated=True)
                held = await _in_worker(reader.analyze)
                assert await _in_worker(held.read) == before
                assert reader.readings == 1 + len(expected)
        assert reader.readings == 4
        async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
            changed = await db.execute(
                """UPDATE eskg_events
                   SET properties=jsonb_build_object('marker','corrected')
                   WHERE tenant_id=%s AND event_type=%s AND event_id=%s
                     AND properties->>'marker'='positive'""",
                (TENANT_ID, _EVENTS[_ROOT][0], _ROOT),
            )
            assert changed.rowcount == 1
        corrected = await _cut(scenario, 3)
        assert set(corrected) == set(_EVENTS)
        assert _digest(corrected[_ROOT]) != _expected(_ROOT)
        assert _digest(corrected[_ANSWER]) == _expected(_ANSWER)
        await _denied(held)
        assert reader.rejections == [*expected, _READING.roots]
        assert reader.readings == 4


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
