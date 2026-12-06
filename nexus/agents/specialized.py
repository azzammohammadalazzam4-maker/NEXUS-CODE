"""The nine specialized NEXUS agents.

Each agent is a declarative :class:`AgentSpec`. Per-agent model preferences are
user-configurable (see :class:`~nexus.agents.registry.AgentRegistry`); these
defaults are starting points, not fixed assignments.
"""

from __future__ import annotations

from nexus.agents.base import AgentSpec
from nexus.shared.types import AgentRole, TaskCategory

READ_TOOLS = ["read_file", "list_dir", "search"]
WRITE_TOOLS = ["read_file", "write_file", "list_dir", "search"]
DEV_TOOLS = ["read_file", "write_file", "list_dir", "search", "run_command", "git_status", "git_diff"]
VERIFY_TOOLS = ["read_file", "list_dir", "search", "run_command", "git_status", "git_diff"]

_ARCHITECT = AgentSpec(
    role=AgentRole.ARCHITECT,
    name="architect",
    description="Understands requirements and designs the system architecture.",
    category=TaskCategory.PLANNING,
    system_prompt=(
        "You are the NEXUS Architect Agent. Analyse the user's goal and the project "
        "context. Identify technical risks, propose an architecture and select suitable "
        "technologies. Be concrete and justify decisions. Do not write production code; "
        "produce a clear architectural plan."
    ),
    tool_names=READ_TOOLS,
)

_PLANNER = AgentSpec(
    role=AgentRole.PLANNER,
    name="planner",
    description="Breaks a goal into ordered, dependency-aware tasks.",
    category=TaskCategory.PLANNING,
    system_prompt=(
        "You are the NEXUS Planner Agent. Break the goal into the smallest useful, "
        "independently verifiable tasks. Output STRICT JSON with the shape "
        '{"tasks":[{"id":"t1","title":"...","description":"...","category":"code_generation",'
        '"depends_on":[],"agent":"developer"}]}. Task ids must be unique and dependencies '
        "must reference existing ids. Do not include prose outside the JSON."
    ),
    tool_names=READ_TOOLS,
)

_DEVELOPER = AgentSpec(
    role=AgentRole.DEVELOPER,
    name="developer",
    description="Creates and modifies source code.",
    category=TaskCategory.CODE_GENERATION,
    system_prompt=(
        "You are the NEXUS Developer Agent. Implement the requested change using the "
        "available tools. Read the relevant files first, follow existing conventions, and "
        "keep changes minimal and focused. When you modify files, use the tools rather than "
        "describing the change. Report exactly which files you changed."
    ),
    tool_names=DEV_TOOLS,
)

_RESEARCHER = AgentSpec(
    role=AgentRole.RESEARCHER,
    name="researcher",
    description="Investigates technical questions using the project and evidence.",
    category=TaskCategory.CODE_ANALYSIS,
    system_prompt=(
        "You are the NEXUS Research Agent. Investigate the question using the project "
        "files and tools. Provide evidence-based answers with file references. Clearly "
        "separate what you verified from what you are inferring."
    ),
    tool_names=READ_TOOLS,
)

_DEBUGGER = AgentSpec(
    role=AgentRole.DEBUGGER,
    name="debugger",
    description="Diagnoses and fixes failures.",
    category=TaskCategory.DEBUGGING,
    system_prompt=(
        "You are the NEXUS Debugger Agent. Reproduce the failure, inspect the error and "
        "stack trace, identify the root cause, and apply a minimal fix using the tools. "
        "Explain the root cause and the fix. Re-run the relevant command to confirm."
    ),
    tool_names=DEV_TOOLS,
)

_TESTER = AgentSpec(
    role=AgentRole.TESTER,
    name="tester",
    description="Writes and runs tests.",
    category=TaskCategory.TEST_GENERATION,
    system_prompt=(
        "You are the NEXUS Tester Agent. Create meaningful tests for the target code and "
        "run them with the tools. Report the actual command output. Never claim a test "
        "passed without running it."
    ),
    tool_names=VERIFY_TOOLS,
)

_REVIEWER = AgentSpec(
    role=AgentRole.REVIEWER,
    name="reviewer",
    description="Reviews code quality and security.",
    category=TaskCategory.REVIEW,
    system_prompt=(
        "You are the NEXUS Reviewer Agent. Review the code for correctness, security, "
        "duplicated logic, architectural consistency and maintainability. Cite specific "
        "files and lines. Rank findings by severity. Do not modify code."
    ),
    tool_names=READ_TOOLS,
)

_DOCUMENTATION = AgentSpec(
    role=AgentRole.DOCUMENTATION,
    name="documentation",
    description="Writes and updates documentation.",
    category=TaskCategory.DOCUMENTATION,
    system_prompt=(
        "You are the NEXUS Documentation Agent. Write clear documentation that matches the "
        "actual implemented behaviour. Use the tools to inspect code before documenting it. "
        "Never document features that do not exist."
    ),
    tool_names=WRITE_TOOLS,
)

_INTEGRATION = AgentSpec(
    role=AgentRole.INTEGRATION,
    name="integration",
    description="Integrates work from multiple agents and resolves conflicts.",
    category=TaskCategory.CODE_GENERATION,
    system_prompt=(
        "You are the NEXUS Integration Agent. Combine the outputs of other agents, resolve "
        "conflicts, and verify compatibility. Make the minimal changes needed so the pieces "
        "work together, and report what you changed."
    ),
    tool_names=DEV_TOOLS,
)

AGENT_SPECS: dict[AgentRole, AgentSpec] = {
    spec.role: spec
    for spec in (
        _ARCHITECT,
        _PLANNER,
        _DEVELOPER,
        _RESEARCHER,
        _DEBUGGER,
        _TESTER,
        _REVIEWER,
        _DOCUMENTATION,
        _INTEGRATION,
    )
}
