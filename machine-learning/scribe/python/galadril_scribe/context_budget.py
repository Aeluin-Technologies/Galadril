"""Bound the next turn using the actual request and the provider's cumulative usage."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol
from uuid import uuid4

from pydantic import JsonValue, TypeAdapter
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
    InstructionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.openai import (
    OpenAIResponsesModel,
    OpenAIResponsesModelSettings,
)
from pydantic_ai.output import OutputObjectDefinition
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets.abstract import ToolsetTool
from pydantic_ai.toolsets.wrapper import WrapperToolset
from pydantic_ai.usage import UsageLimits
from structlog.stdlib import get_logger

from galadril_scribe.contracts import TokenWindow
from galadril_scribe.dependencies import Dependencies

logger = get_logger(__name__)


def closing_due(elapsed: float, previous: float) -> bool:
    """Reserve the writing half when repeating the last tool round would consume it."""
    return elapsed + max(0.0, elapsed - previous) >= 0.5


def conclusion_due(remaining: int | None) -> bool:
    """Share the closing threshold between the prompt and the request planner."""
    return remaining is not None and remaining <= 3


def unique_blocks(blocks: tuple[str, ...]) -> tuple[str, ...]:
    """Preserve precedence. Only byte-identical coordination blocks are redundant."""
    return tuple(dict.fromkeys(blocks))


@dataclass(frozen=True, slots=True)
class Forecast:
    """Reserve generation space before sending a request, including the closing turn."""

    final: bool
    output: int
    reserved: int
    review: bool

    @classmethod
    def plan(
        cls,
        *,
        limit: int,
        spent: int,
        incoming: int,
        maximum: int,
        calls: int,
        window: TokenWindow | None = None,
        elapsed_fraction: float = 0.0,
        recent_growth: int = 0,
        synthesis_due: bool = False,
    ) -> Forecast:
        """Reserve the last half of an opted-in deadline for structured synthesis.

        Request limits do not account for time spent persisting tool effects.
        Signal review after the first quarter so another evidence round can
        finish before the midpoint. The outer timeout remains authoritative.
        """
        available = limit - spent - incoming
        if calls < 1 or available < min(maximum, 512):
            raise UsageLimitExceeded("Insufficient budget for the next answer")
        # Reserve a working allowance, without locking the provider's full
        # window into a future request. Unused capacity stays in the pool.
        ceiling = (
            maximum
            if window is None
            else min(window.output, window.context - incoming)
        )
        if ceiling < min(maximum, 512):
            raise UsageLimitExceeded("Model context window exhausted")
        writing = maximum if window is None else min(ceiling, 2 * maximum)
        # A second batch of similar size must still leave room for synthesis.
        # Shrinking history never earns credit against future provider usage.
        headroom = max(512, incoming // 5, recent_growth)
        closing = incoming + writing + headroom
        verification = incoming + min(maximum, 1536)
        final = (
            calls == 1
            or synthesis_due
            or elapsed_fraction >= 0.5
            or available < closing + min(1024, maximum)
            or (window is not None and conclusion_due(calls))
        )
        reserve = 0 if final else closing
        if (
            not final
            and elapsed_fraction < 0.25
            and calls > 2
            and not (window is not None and conclusion_due(calls - 1))
            and available >= closing + verification + maximum
        ):
            reserve += verification
        return cls(
            final,
            min(ceiling, available - reserve),
            reserve,
            not final and reserve == closing,
        )


class _WithMetadata(Protocol):
    @property
    def metadata(self) -> object: ...


def _has_metadata(part: _WithMetadata) -> bool:
    return part.metadata is not None


def instruction_receipts(
    skills: tuple[str, ...], parts: tuple[str, ...]
) -> set[str]:
    """Fingerprint only full registered blocks included in provider instructions."""
    return {
        hashlib.sha256(block.encode()).hexdigest()
        for block in skills
        if block and any(block in part for part in parts)
    }


_RECORD = TypeAdapter(dict[str, JsonValue])


def _delivery_markers(text: str) -> Iterable[str]:
    """Accept legacy passage canaries or a complete structured evidence row.

    A chunk ending after the metadata must never attest delivery of its body.
    Distinct marker namespaces keep truncated records out of the legacy path.
    """
    for match in re.finditer(r"trace[a-f0-9]{32}\b", text):
        yield match.group()
    if "entry" not in text:
        return
    for line in text.split("\n"):
        if "entry" not in line:
            continue
        try:
            row = _RECORD.validate_json(line)
        except ValueError:
            continue
        marker, body = row.get("receipt"), row.get("text")
        if (
            isinstance(marker, str)
            and re.fullmatch(r"entry[a-f0-9]{32}", marker)
            and isinstance(body, str)
            and body.strip()
        ):
            yield marker


def passage_receipts(text: str) -> set[str]:
    """Resolve anonymous canaries in one bounded passage without logging content."""
    result: set[str] = set()
    for index, marker in enumerate(_delivery_markers(text)):
        if index == 128:
            break
        result.add(hashlib.sha256(marker.encode()).hexdigest())
    return result


def delivery_receipts(messages: Sequence[ModelMessage]) -> set[str]:
    """Hash anonymous per-passage canaries from returned hits, never prompts or replies."""
    result: set[str] = set()
    for message in messages:
        for part in message.parts:
            if (
                not isinstance(part, ToolReturnPart)
                or part.tool_name != "document_search"
            ):
                continue
            try:
                page = TypeAdapter(dict[str, JsonValue]).validate_json(
                    part.model_response_str()
                )
            except ValueError:
                continue
            hits = page.get("hits")
            if not isinstance(hits, list):
                continue
            for hit in hits[:20]:
                text = hit.get("text") if isinstance(hit, dict) else None
                if isinstance(text, str):
                    result.update(passage_receipts(text))
    return result


def project_evidence(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """Use references for exact repeated results in this request, never across runs.

    The first complete result keeps all citations, checksums and excerpts.
    The persisted history and the evidence archive retain every original.
    """
    seen: dict[tuple[str, bytes], str] = {}

    passages: dict[bytes, tuple[str, int]] = {}

    def projected_page(part: ToolReturnPart, raw: bytes) -> ToolReturnPart:
        # Never combine identical wording from different sources or revisions.
        try:
            page = TypeAdapter(dict[str, JsonValue]).validate_json(raw)
        except ValueError:
            return part
        rows = page.get("hits")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
            return part
        compacted: list[JsonValue] = []
        changed = False
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or not all(
                isinstance(row.get(k), str) and row[k]
                for k in ("sourceId", "unitId", "sourceChecksum", "text")
            ):
                compacted.append(row)
                continue
            scores = {
                key: row[key]
                for key in ("similarity", "relevance", "graphScore")
                if key in row
            }
            encoded = json.dumps(
                {k: v for k, v in row.items() if k not in scores},
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
            key = hashlib.sha256(encoded).digest()
            if key not in passages or len(encoded) < 512:
                passages[key] = (part.tool_call_id, index)
                compacted.append(row)
                continue
            origin, position = passages[key]
            compacted.append(
                {
                    **scores,
                    "identical_hit_of": origin,
                    "index": position,
                    "sha256": key.hex(),
                }
            )
            changed = True
        if changed:
            page["hits"] = compacted
            return replace(part, content=page)
        return part

    def compact(part: ToolReturnPart) -> ToolReturnPart:
        if part.tool_name not in {
            "document_search",
            "current_references",
            "current_facts",
        } or _has_metadata(part):
            return part
        raw = part.model_response_str().encode()
        if len(raw) < 256:
            return part
        digest = hashlib.sha256(raw).digest()
        key = (part.tool_name, digest)
        if key not in seen:
            seen[key] = part.tool_call_id
            return (
                projected_page(part, raw)
                if part.tool_name == "document_search"
                else part
            )
        return replace(
            part,
            content={"identical_result_of": seen[key], "sha256": digest.hex()},
        )

    return [
        replace(
            message,
            parts=[
                compact(part) if isinstance(part, ToolReturnPart) else part
                for part in message.parts
            ],
        )
        if isinstance(message, ModelRequest)
        else message
        for message in messages
    ]


def _size(text: str) -> int:
    # Byte-based preflight only. The next turn calibrates against reported usage.
    return (len(text.encode()) + 2) // 3


class DeferredSchemas(WrapperToolset[Dependencies]):
    """Let native tool search discover large schemas after normal policy resolution."""

    async def get_tools(
        self, ctx: RunContext[Dependencies]
    ) -> dict[str, ToolsetTool[Dependencies]]:
        tools = await self.wrapped.get_tools(ctx)
        if not isinstance(ctx.model, OpenAIResponsesModel):
            return tools
        result: dict[str, ToolsetTool[Dependencies]] = {}
        for name, tool in tools.items():
            definition = tool.tool_def
            if (
                not definition.defer_loading
                and not definition.sequential
                and len(json.dumps(definition.parameters_json_schema)) >= 2500
            ):
                tool = replace(
                    tool, tool_def=replace(definition, defer_loading=True)
                )
            result[name] = tool
        return result


@dataclass(frozen=True, slots=True)
class Components:
    """Attribution estimates exclude provider framing and hidden reasoning."""

    instructions: int
    skills: int
    tools: int
    history: int
    evidence: int
    media: int

    @property
    def total(self) -> int:
        return (
            self.instructions
            + self.skills
            + self.tools
            + self.history
            + self.evidence
            + self.media
        )

    @classmethod
    def for_turn(
        cls,
        context: ModelRequestContext,
        skills: tuple[str, ...],
        *,
        closing: bool,
        owner: str | None = None,
    ) -> Components:
        """Price the immutable closing view before rejecting a scheduled synthesis.

        A long placeholder reserves space for the actual token count. The real
        instruction is built once the output allowance has been established.
        """
        view = _synthesis(context, 2**53, owner=owner) if closing else context
        return cls.measure(view, skills)

    @classmethod
    def measure(
        cls, context: ModelRequestContext, skills: tuple[str, ...]
    ) -> Components:
        params = context.model_request_parameters
        instructions = sum(
            _size(part.content) for part in params.instruction_parts or ()
        )
        skill_size = sum(
            _size(block)
            for block in skills
            if any(
                block in part.content for part in params.instruction_parts or ()
            )
        )
        skill_size = min(skill_size, instructions)
        tools = sum(
            _size(tool.name)
            + _size(tool.description or "")
            + _size(
                json.dumps(
                    tool.parameters_json_schema,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
            for tool in (*params.function_tools, *params.output_tools)
            if not tool.defer_loading or tool.name in params.revealed_tool_names
        )
        if params.output_object is not None:
            instructions += _size(
                json.dumps(
                    params.output_object.json_schema, separators=(",", ":")
                )
            )
        history = evidence = media = 0
        for message in context.messages:
            history += 6
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    evidence += _size(part.model_response_str())
                elif isinstance(part, UserPromptPart):
                    if isinstance(part.content, str):
                        history += _size(part.content)
                    else:
                        for item in part.content:
                            if isinstance(item, str):
                                history += _size(item)
                            else:
                                media += 2048
                elif isinstance(part, (SystemPromptPart, TextPart)):
                    history += _size(part.content)
                elif isinstance(part, ToolCallPart):
                    history += _size(part.args_as_json_str()) + _size(
                        part.tool_name
                    )
                else:
                    history += 16
        return cls(
            instructions - skill_size,
            skill_size,
            tools,
            history,
            evidence,
            media,
        )


_VISIBLE_ALIAS = re.compile(r"\^([A-Z])\[0-9\]\{2,3\}\$")
_SOURCE_DECLARATION = re.compile(r"([A-Z][0-9]{2,3})=(direct|[a-f0-9]{24})")


def _current_choices(
    messages: Sequence[ModelMessage], owner: str | None
) -> dict[str, list[str]]:
    """Restrict suggestions, never grant access. Only the current turn can narrow choices."""
    for index in range(len(messages) - 1, -1, -1):
        # A tool may append its own UserPromptPart for text or media. It can
        # deliver evidence but can never declare or replace the owner scope.
        if any(
            isinstance(item, ToolReturnPart) for item in messages[index].parts
        ):
            continue
        for part in reversed(messages[index].parts):
            if not isinstance(part, UserPromptPart):
                continue
            # Media.content puts the request first. Attachment text and
            # prefetched evidence must never supply a source declaration.
            content = part.content
            prompt = (
                content
                if isinstance(content, str)
                else next(iter(content), None)
            )
            # A detached tool attachment may appear as another user message.
            # Bind to the actual run input, never to its appended content.
            if owner is not None and prompt != owner:
                continue
            if not isinstance(prompt, str):
                raise ValueError("Missing current source declaration")
            lines = [
                line
                for line in prompt.splitlines()
                if line.startswith("@sources ")
            ]
            if len(lines) != 1 or len(lines[0]) > 4096:
                raise ValueError("Missing or repeated source declaration")
            seen = {s[:24] for s in delivery_receipts(messages[index + 1 :])}
            result: dict[str, list[str]] = {}
            keys: set[str] = set()
            for item in lines[0].split()[1:]:
                match = _SOURCE_DECLARATION.fullmatch(item)
                if match is None or match[1] in keys:
                    raise ValueError("Invalid source binding")
                alias, stamp = match.groups()
                keys.add(alias)
                if stamp == "direct" or stamp in seen:
                    result.setdefault(alias[0], []).append(alias)
            return result
    raise ValueError("No current request")


def observed_output(
    output: OutputObjectDefinition | None,
    messages: Sequence[ModelMessage],
    *,
    owner: str | None = None,
) -> OutputObjectDefinition | None:
    """Close opt-in project alias fields over observed hits, leaving other formats intact.

    Declarations and retrieval markers are untrusted presentation hints. The
    owner still verifies entitlement, full delivery, pages and versions before use.
    Never mutate the shared definition or accept a receipt from an older turn.
    """
    if output is None or output.name != "project_answer":
        return output
    choices: dict[str, list[str]] | None = None

    def resolve(node: JsonValue) -> JsonValue:
        nonlocal choices
        if isinstance(node, list):
            return [resolve(item) for item in node]
        if not isinstance(node, dict):
            return node
        pattern = node.get("pattern")
        if (
            node.get("type") == "string"
            and isinstance(pattern, str)
            and (match := _VISIBLE_ALIAS.fullmatch(pattern))
        ):
            if choices is None:
                choices = _current_choices(messages, owner)
            allowed = choices.get(match[1], [])
            if not 1 <= len(allowed) <= 32:
                raise ValueError("Retrieve or group records before synthesis")
            return {"type": "string", "enum": list[JsonValue](sorted(allowed))}
        return {key: resolve(value) for key, value in node.items()}

    original = TypeAdapter(dict[str, JsonValue]).validate_python(
        output.json_schema
    )
    closed = {key: resolve(item) for key, item in original.items()}
    return (
        replace(output, json_schema=closed) if choices is not None else output
    )


def _synthesis(
    context: ModelRequestContext, maximum: int, *, owner: str | None = None
) -> ModelRequestContext:
    """Close structured research without replaying private reasoning or changing evidence roles."""
    # Hosted results may exist only by provider item ID. In that case the
    # original response sequence, including paired reasoning, must be replayed.
    hosted = any(
        isinstance(part, (NativeToolCallPart, NativeToolReturnPart))
        for message in context.messages
        for part in message.parts
    )
    settings: ModelSettings = {**(context.model_settings or {})}
    if not hosted and isinstance(context.model, OpenAIResponsesModel):
        settings.update(
            OpenAIResponsesModelSettings(openai_send_reasoning_ids=False)
        )
    messages: list[ModelMessage] = []
    for message in context.messages:
        if not hosted and isinstance(message, ModelResponse):
            kept = [
                part
                for part in message.parts
                if not isinstance(part, ThinkingPart)
            ]
            if kept:
                messages.append(replace(message, parts=kept))
        else:
            messages.append(message)
    parameters = context.model_request_parameters
    return replace(
        context,
        messages=messages,
        model_settings=settings,
        model_request_parameters=replace(
            parameters,
            native_tools=[],
            function_tools=[],
            output_object=observed_output(
                parameters.output_object, messages, owner=owner
            ),
            instruction_parts=[
                *(parameters.instruction_parts or ()),
                InstructionPart(
                    f"Research has ended. The only task now is to fill the final JSON object. The hard limit is {maximum} tokens for reasoning and answer combined. "
                    "Proceed directly to writing. Preserve all supported claims, contrary evidence, dates and source references. Express gaps briefly inside the relevant fields. "
                    "Omit process commentary, transcripts, planning and tool simulations. Use concise prose and avoid repeating details across fields. Complete every field."
                ),
            ],
        ),
    )


@dataclass
class ContextBudget(AbstractCapability[Dependencies]):
    """Run-owned prediction. Cached inputs still count against the token ceiling."""

    limits: UsageLimits
    skills: tuple[str, ...] = ()
    recheck: Callable[[Dependencies], Awaitable[None]] | None = None
    output: OutputObjectDefinition | None = None
    reserve_structured_output: bool = False
    window: TokenWindow | None = None
    elapsed_fraction: Callable[[], float] | None = None
    cache_key: str = field(
        default_factory=lambda: uuid4().hex, init=False, repr=False
    )
    previous: int = field(default=0, init=False)
    synthesis_due: bool = field(default=False, init=False)
    previous_fraction: float | None = field(default=None, init=False)

    delivered: set[str] = field(default_factory=set, init=False, repr=False)

    async def after_model_request(
        self,
        ctx: RunContext[Dependencies],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        """Emit only digests of disposable measurement markers after billed inference."""
        if (
            os.environ.get("GALADRIL_E2E_QUALIFICATION") == "draft"
            and response.usage.input_tokens
        ):
            instructions = (
                request_context.model_request_parameters.instruction_parts or ()
            )
            for digest in sorted(
                instruction_receipts(
                    self.skills, tuple(part.content for part in instructions)
                )
            ):
                logger.info("scribe.context.instruction", receipt=digest)
            for digest in sorted(
                delivery_receipts(request_context.messages) - self.delivered
            ):
                if len(self.delivered) >= 256:
                    break
                self.delivered.add(digest)
                logger.info("scribe.context.delivery", receipt=digest)
        return response

    async def before_model_request(
        self,
        ctx: RunContext[Dependencies],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        if self.recheck is not None:
            await self.recheck(ctx.deps)
        limits = self.limits
        projected = project_evidence(request_context.messages)
        context = replace(request_context, messages=projected)
        parameters = context.model_request_parameters
        if (
            self.output is not None
            and parameters.output_mode == "text"
            and isinstance(ctx.model, OpenAIResponsesModel)
            and ctx.model.profile.get("supports_json_schema_output", False)
        ):
            parameters = replace(
                parameters, output_mode="native", output_object=self.output
            )
            context = replace(context, model_request_parameters=parameters)
        usage = ctx.usage
        structured = self.output is not None and parameters.allow_text_output
        elapsed = (
            self.elapsed_fraction()
            if structured
            and self.reserve_structured_output
            and usage.requests > 0
            and self.elapsed_fraction is not None
            else 0.0
        )
        prompt = ctx.prompt
        first = (
            prompt
            if isinstance(prompt, str)
            else next(iter(prompt or ()), None)
        )
        owner = first if isinstance(first, str) else None
        previous = self.previous_fraction
        if usage.requests > 0:
            self.previous_fraction = elapsed
        closing = structured and (
            self.synthesis_due
            or closing_due(
                elapsed, previous if previous is not None else elapsed
            )
        )
        components = Components.for_turn(
            context, self.skills, closing=closing, owner=owner
        )
        last = next(
            (
                m.usage.input_tokens
                for m in reversed(projected)
                if isinstance(m, ModelResponse) and m.usage.input_tokens
            ),
            0,
        )
        estimate = components.total
        growth = 0
        if self.previous and last:
            growth = max(0, components.total - self.previous)
            estimate = last + growth
        self.previous = components.total
        estimate += max(128, estimate // 10)
        settings: ModelSettings = {**(context.model_settings or {})}
        if isinstance(ctx.model, OpenAIResponsesModel):
            settings.update(
                OpenAIResponsesModelSettings(
                    openai_prompt_cache_key=self.cache_key
                )
            )
        maximum = settings.get("max_tokens", 4096)
        plan = Forecast.plan(
            synthesis_due=closing,
            recent_growth=growth
            if structured and self.reserve_structured_output
            else 0,
            elapsed_fraction=elapsed,
            window=self.window
            if structured and limits.total_tokens_limit is not None
            else None,
            limit=limits.total_tokens_limit
            if limits.total_tokens_limit is not None
            else 2**53,
            spent=usage.total_tokens,
            incoming=estimate,
            maximum=maximum,
            calls=(
                limits.request_limit
                if limits.request_limit is not None
                else 2**31
            )
            - usage.requests,
        )
        # A small tool result must not reopen a completed review. This state
        # belongs to one generation, including any structured output repair.
        if structured and self.reserve_structured_output:
            self.synthesis_due = plan.review or plan.final
        if plan.final and structured:
            context = _synthesis(
                replace(context, model_settings=settings),
                plan.output,
                owner=owner,
            )
            settings = {**(context.model_settings or {})}
            if (
                self.reserve_structured_output
                and isinstance(ctx.model, OpenAIResponsesModel)
                and usage.requests > 0
                and settings.get("openai_reasoning_effort") == "medium"
            ):
                settings.update(
                    OpenAIResponsesModelSettings(openai_reasoning_effort="low")
                )
                logger.info("scribe.context.reservation", reduced=1)
            parameters = context.model_request_parameters
            components = Components.measure(context, self.skills)
        logger.info(
            "scribe.context.budget",
            instructions=components.instructions,
            skills=components.skills,
            tools=components.tools,
            history=components.history,
            evidence=components.evidence,
            media=components.media,
            estimate=estimate,
            cache_read=usage.cache_read_tokens,
            reserved=plan.reserved,
            output=plan.output,
            closing=int(plan.final),
        )
        if plan.output != maximum:
            settings["max_tokens"] = plan.output
        if plan.review:
            parameters = replace(
                parameters,
                instruction_parts=[
                    *(parameters.instruction_parts or ()),
                    InstructionPart(
                        "Last research turn. Check conflicting evidence and outstanding citations together. Reserve the next turn for writing the complete requested output."
                    ),
                ],
            )
        if plan.final and parameters.allow_text_output and not structured:
            settings["tool_choice"] = "none"
            parameters = replace(
                parameters,
                native_tools=[],
                instruction_parts=[
                    *(parameters.instruction_parts or ()),
                    InstructionPart(
                        "Research is closed. Do not output simulated tools, plans or internal actions. Answer the original request now. Verify dates, contradictions, sources and requested output against available evidence. Respect the exact requested format. State unresolved gaps within that format and finish without new tools."
                    ),
                ],
            )
        return replace(
            context,
            model_settings=settings,
            model_request_parameters=parameters,
        )
