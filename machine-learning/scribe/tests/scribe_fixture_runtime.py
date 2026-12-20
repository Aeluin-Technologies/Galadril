"""Protocol characterization for injected transports. Excluded from the Scribe service."""

import httpx
from galadril_scribe.builtin import ActivitySink, SecretPolicy
from galadril_scribe.contracts import ModelConfig, RunRequest, Settings
from galadril_scribe.runtime import ModelSelectionFailure, Runtime
from pydantic_ai.models import Model
from pydantic_ai.models.openai import (
    OpenAIChatModel,
    OpenAIResponsesModel,
    OpenAIResponsesModelSettings,
)
from pydantic_ai.profiles import merge_profile
from pydantic_ai.profiles.openai import OpenAIModelProfile, openai_model_profile
from pydantic_ai.providers.openai import OpenAIProvider


def _fixture_provider(
    config: ModelConfig, settings: Settings, client: httpx.AsyncClient
) -> Model:
    """Pin endpoints and credentials explicitly rather than inheriting SDK environment."""
    key = config.api_key
    if config.provider == "openai":
        key = key or settings.openai_api_key
        if key is None:
            if settings.chatgpt_enabled:
                from galadril_scribe.chatgpt_model import UnavailableModel

                return UnavailableModel(config.model)
            raise ModelSelectionFailure("OpenAI requires an API key")
        # Explicit capabilities keep new model IDs usable with the pinned SDK.
        profile = openai_model_profile(config.model)
        if config.reasoning_efforts:
            profile = merge_profile(
                profile,
                OpenAIModelProfile(
                    openai_supports_encrypted_reasoning_content=True,
                    openai_supports_reasoning=True,
                    supports_thinking=True,
                ),
            )
        return OpenAIResponsesModel(
            config.model,
            profile=profile,
            provider=OpenAIProvider(
                base_url="https://api.openai.com/v1",
                api_key=key.get_secret_value(),
                http_client=client,
            ),
            settings=OpenAIResponsesModelSettings(openai_store=False),
        )
    return OpenAIChatModel(
        config.model,
        profile=OpenAIModelProfile(supports_json_schema_output=True),
        provider=OpenAIProvider(
            base_url=config.base_url,
            api_key=key.get_secret_value() if key else "local",
            http_client=client,
        ),
    )


class FixtureRuntime(Runtime):
    """Provide recorded and mock model factories for test-only entrypoints."""

    _fixture_provider = staticmethod(_fixture_provider)

    async def _prepare_generation_model(
        self,
        alias: str,
        request: RunRequest,
        policy: SecretPolicy,
        emit: ActivitySink,
    ) -> Model:
        """Resolve the account-specific model inside the run lifetime."""
        selected = self.models[alias]
        if (
            self.chatgpt is not None
            and request.openai_owner_id is not None
            and self.settings.models[alias].provider == "openai"
        ):
            from galadril_scribe.chatgpt_model import ChatGPTModel

            config = self.settings.models[alias]
            selected = ChatGPTModel(
                config.model,
                accounts=self.chatgpt,
                owner=request.openai_owner_id,
                api_key=config.api_key or self.settings.openai_api_key,
                client=self.client,
                emit=emit,
                profile=openai_model_profile(config.model),
                protect=policy.register_secret,
            )
            selected.api_only = (
                await self.chatgpt.status(request.openai_owner_id)
            ).quota_exhausted
        return selected
