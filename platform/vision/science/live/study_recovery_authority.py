"""Live transfer authorization and exact recovery of a persisted Vision study."""

import sys
from dataclasses import replace

import pytest
from assertions import eventually
from clients import (
    TENANT_ID,
    UPLOADER_ID,
    RelationshipSpec,
)
from environment import CommandFailure
from gateway_scenario import gateway_scenario
from study_manifest import Upload
from study_release import (
    authorize_transfer,
    can_execute,
    read_ledger,
    require_denial,
    require_transfer_refusal,
    restore_context,
)
from study_review import StudyReview
from study_trial import StudyOrigin, run_adjusted_study


@pytest.fixture
def anyio_backend() -> str:
    """Use the production event loop."""
    return "asyncio"


@pytest.mark.anyio
async def test_study_recovery_authority() -> None:
    """Reauthorize the exact checkpoint and each subsequent release."""
    async with gateway_scenario() as scenario:
        origins: list[StudyOrigin] = []
        uploads: list[Upload] = []

        def record(key: str, content: bytes) -> None:
            uploads.append(Upload.capture(key, content))

        handoff, entity, key = await run_adjusted_study(
            scenario, capture_input=origins.append, on_subject=record
        )
        (origin,) = origins
        review = StudyReview(handoff, entity, key, origin, tuple(uploads))
        row = await read_ledger(handoff, key)
        restore = handoff.restore(row)
        call = scenario.environment.worker_request
        assert await can_execute(scenario)
        await authorize_transfer(
            call, await restore_context(call, handoff, restore), handoff.target
        )
        for wrong in (
            handoff.restore(replace(row, wire=row.wire + " ")),
            replace(handoff, proof=handoff.proof + " ").restore(row),
            {**restore, "tenantId": "isolated_e2e_tenant"},
        ):
            await require_denial(call, "runtime", wrong)

        review_call = scenario.environment.review_request
        initial = await review.check(review_call, probe=True)
        await scenario.environment.restart_upload_gateway()
        await eventually(
            lambda: scenario.gateway.gol_authoring_ready(
                scenario.uploader_token
            ),
            timeout_seconds=90,
            description="Gateway after study publication",
        )
        context = await restore_context(call, handoff, restore)
        grants = tuple(
            RelationshipSpec("tenant", TENANT_ID, role, "user", UPLOADER_ID)
            for role in ("administrator", "member")
        )
        try:
            for grant in grants:
                await scenario.spicedb.delete(grant)
            assert not await can_execute(scenario)
            await require_transfer_refusal(call, context, handoff.target)
            await require_denial(call, "runtime", restore)
            try:
                await review.open(call)
            except CommandFailure as error:
                if (
                    not str(error)
                    .rstrip()
                    .endswith("GOL worker runtime returned 403")
                ):
                    raise AssertionError(
                        "Expected review authorization denial"
                    ) from None
            else:
                raise AssertionError("Revoked actor received review authority")
            print("Review source authorization revoked", flush=True)
        finally:
            await scenario.spicedb.touch(*grants)
        assert await can_execute(scenario)
        await authorize_transfer(
            call, await restore_context(call, handoff, restore), handoff.target
        )
        if await review.check(review_call) != initial:
            raise AssertionError("Study commitment changed after restart")
        print("Review identical after fresh authorization", flush=True)
        if await read_ledger(handoff, key) != row:
            raise AssertionError("Restore changed a persisted execution")


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
