"""Exercise browser admission against the live identity, storage and inspection stack."""

import sys

import pytest
from authentication import browser_cookie_snapshot, login_user
from browser import run_browser_suite
from clients import TENANT_ID, UPLOADER_ID
from gateway_scenario import gateway_scenario


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asynchronous backend."""
    return "asyncio"


@pytest.mark.anyio
async def test_mixed_library_transfer_in_chromium() -> None:
    """Upload actual bytes with the same operator package as the SDK clients."""
    async with gateway_scenario(models=True):
        await login_user(UPLOADER_ID, TENANT_ID)
        await run_browser_suite(
            "upload-live.spec.ts",
            {"cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID)},
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
