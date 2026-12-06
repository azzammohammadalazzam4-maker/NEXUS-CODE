"""Shared, provider- and app-independent primitives.

Everything in ``nexus.shared`` is a leaf dependency: it must not import from
``nexus.core``, ``nexus.providers`` or any application package. This keeps the
contract layer (types, schemas, protocols, errors) stable and reusable by the
core engine, the providers, the agents, the API and the SDKs alike.
"""

from nexus.shared import errors, schemas, types

__all__ = ["errors", "schemas", "types"]
