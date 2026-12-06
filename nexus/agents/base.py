"""Base agent implementation.

Agents never call provider HTTP directly. They describe a :class:`TaskProfile`,
hand a request builder to the router, and (when the selected model supports it)
run a bounded tool-calling loop. This keeps provider handling in one place and
makes every agent work with any configured model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from nexus.core.db import Database
from nexus.core.logging_setup import get_logger
from nexus.intelligence.router import AdaptiveModelRouter
from nexus.shared.schemas import ChatMessage, GenerationRequest, TaskProfile, TokenUsage, ToolCall
from nexus.shared.types import (
    AgentModelPolicy,
    AgentRole,
    Capability,
    MessageRole,
    RoutingMode,
    TaskCategory,
)
from nexus.tools.registry import ToolRuntime

log = get_logger("agents")


@dataclass
class AgentSpec:
    role: AgentRole
    name: str
    description: str
    system_prompt: str
    category: TaskCategory = TaskCategory.GENERAL
    tool_names: list[str] = field(default_factory=list)
    allow_tools: bool = True
    model_policy: AgentModelPolicy = AgentModelPolicy.AUTOMATIC
    preferred_model: str | None = None
    routing_mode: RoutingMode | None = None
    max_output_tokens: int = 2048


@dataclass
class AgentResult:
    agent: str
    role: AgentRole
    output: str
    success: bool = True
    iterations: int = 0
    tool_calls_made: int = 0
    usage: TokenUsage = field(default_factory=TokenUsage)
    model: str | None = None
    provider: str | None = None
    notes: list[str] = field(default_factory=list)


class BaseAgent:
    def __init__(
        self,
        spec: AgentSpec,
        router: AdaptiveModelRouter,
        tools: ToolRuntime,
        *,
        db: Database | None = None,
        events=None,
        project_id: str | None = None,
    ) -> None:
        self.spec = spec
        self.router = router
        self.tools = tools
        self.db = db
        self.events = events
        self.project_id = project_id

    # -- public API ------------------------------------------------------- #
    async def run(
        self,
        prompt: str,
        *,
        context: str = "",
        max_iterations: int = 8,
        task_id: str | None = None,
    ) -> AgentResult:
        messages: list[ChatMessage] = []
        if self.spec.system_prompt:
            messages.append(ChatMessage(role=MessageRole.SYSTEM, content=self.spec.system_prompt))
        user_content = prompt if not context else f"{prompt}\n\n---\nContext:\n{context}"
        messages.append(ChatMessage(role=MessageRole.USER, content=user_content))

        tool_specs = (
            self.tools.specs(self.spec.tool_names) if self.spec.allow_tools and self.spec.tool_names else []
        )
        usage = TokenUsage(input_tokens=0, output_tokens=0)
        tool_calls_made = 0
        last_model: str | None = None
        last_provider: str | None = None
        notes: list[str] = []

        for iteration in range(1, max_iterations + 1):
            profile = TaskProfile(
                category=self.spec.category,
                required_capabilities={Capability.TEXT_GENERATION},
                optional_capabilities={Capability.TOOL_CALLING} if tool_specs else set(),
                estimated_context_tokens=self._estimate_tokens(messages),
                description=self.spec.description,
            )

            def build_request(model) -> GenerationRequest:
                supports_tools = bool(tool_specs) and Capability.TOOL_CALLING in model.capabilities
                if tool_specs and not supports_tools:
                    notes.append(
                        f"Model {model.provider_id}/{model.model_id} does not declare tool calling; "
                        "running without tools this iteration."
                    )
                return GenerationRequest(
                    model=model.model_id,
                    messages=list(messages),
                    tools=tool_specs if supports_tools else [],
                    max_tokens=self.spec.max_output_tokens,
                )

            result = await self.router.generate(
                profile,
                build_request,
                mode=self._routing_mode(),
                preferred=self.spec.preferred_model,
                agent_role=self.spec.role.value,
                project_id=self.project_id,
                strict_manual=self.spec.model_policy == AgentModelPolicy.PINNED,
            )
            last_model, last_provider = result.model, result.provider_id
            usage = _add_usage(usage, result.usage)

            if result.tool_calls and tool_specs:
                messages.append(
                    ChatMessage(
                        role=MessageRole.ASSISTANT,
                        content=result.text,
                        tool_calls=result.tool_calls,
                    )
                )
                for call in result.tool_calls:
                    tool_result = await self.tools.execute(
                        call.name,
                        call.arguments,
                        agent_name=self.spec.name,
                        task_id=task_id,
                    )
                    tool_calls_made += 1
                    messages.append(
                        ChatMessage(
                            role=MessageRole.TOOL,
                            content=tool_result.to_message(),
                            tool_call_id=call.id,
                            name=call.name,
                        )
                    )
                continue

            return AgentResult(
                agent=self.spec.name,
                role=self.spec.role,
                output=result.text,
                success=True,
                iterations=iteration,
                tool_calls_made=tool_calls_made,
                usage=usage,
                model=last_model,
                provider=last_provider,
                notes=notes,
            )

        notes.append(f"Reached the {max_iterations}-iteration limit without a final answer.")
        return AgentResult(
            agent=self.spec.name,
            role=self.spec.role,
            output="(iteration limit reached before the agent produced a final answer)",
            success=False,
            iterations=max_iterations,
            tool_calls_made=tool_calls_made,
            usage=usage,
            model=last_model,
            provider=last_provider,
            notes=notes,
        )

    # -- helpers ---------------------------------------------------------- #
    def _routing_mode(self) -> RoutingMode | None:
        if self.spec.model_policy == AgentModelPolicy.PINNED:
            return RoutingMode.MANUAL
        return self.spec.routing_mode

    @staticmethod
    def _estimate_tokens(messages: list[ChatMessage]) -> int:
        chars = sum(len(m.content or "") for m in messages)
        return max(1, chars // 4)


def _add_usage(total: TokenUsage, delta: TokenUsage) -> TokenUsage:
    def add(a: int | None, b: int | None) -> int | None:
        if a is None and b is None:
            return None
        return (a or 0) + (b or 0)

    return TokenUsage(
        input_tokens=add(total.input_tokens, delta.input_tokens),
        output_tokens=add(total.output_tokens, delta.output_tokens),
        cached_tokens=add(total.cached_tokens, delta.cached_tokens),
    )
