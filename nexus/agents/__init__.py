"""Agent system: a shared base agent plus nine specialized agents."""

from nexus.agents.base import AgentResult, AgentSpec, BaseAgent
from nexus.agents.registry import AgentRegistry
from nexus.agents.specialized import AGENT_SPECS

__all__ = ["AgentResult", "AgentSpec", "BaseAgent", "AgentRegistry", "AGENT_SPECS"]
