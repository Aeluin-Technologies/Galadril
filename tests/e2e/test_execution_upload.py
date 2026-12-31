"""Authenticate, store and inspect real uploads across the execution boundary."""

import pytest
from clients import GraphQLOperationError
from gateway_scenario import gateway_scenario
from pengolo_library import upload_pengolo_file


@pytest.fixture
def anyio_backend() -> str:
    """Use the asyncio transport of the live Gateway fixture."""
    return "asyncio"


@pytest.mark.anyio
async def test_remote_inspection_is_mandatory() -> None:
    """Prove neither a remote outage nor a scanner outage selects a fallback."""
    async with gateway_scenario(models=True) as scenario:
        await upload_pengolo_file(scenario.gateway, name="first.txt")
        for service in ("execution", "upload-antivirus"):
            async with scenario.environment.inspection_outage(service):
                with pytest.raises(GraphQLOperationError) as rejected:
                    await upload_pengolo_file(
                        scenario.gateway, name=f"offline-{service}.txt"
                    )
                assert rejected.value.status_code == 200
                assert any(
                    error.get("path") == ["finishPengoloUpload"]
                    for error in rejected.value.errors
                )
            try:
                await upload_pengolo_file(
                    scenario.gateway, name=f"returned-{service}.txt"
                )
            except GraphQLOperationError as error:
                error.add_note(f"Upload after restoring {service}")
                raise


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--tb=short"])
    )
