"""Intelligence layer: adaptive routing, resource monitoring, usage tracking.

Nothing in this package trains model weights. The "adaptive" component learns
routing *preferences* from structured execution outcomes only.
"""

from nexus.intelligence.adaptive import AdaptiveIntelligence
from nexus.intelligence.resources import ResourceMonitor, ResourceSnapshot
from nexus.intelligence.router import AdaptiveModelRouter
from nexus.intelligence.usage import UsageTracker

__all__ = [
    "AdaptiveIntelligence",
    "ResourceMonitor",
    "ResourceSnapshot",
    "AdaptiveModelRouter",
    "UsageTracker",
]
