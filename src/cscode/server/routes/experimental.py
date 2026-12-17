"""/api/experimental — default landing zone for new endpoints.

Convention, as OpenCode v2.5.1 actually implements it (``protocol/src/groups/
experimental.ts``): routes live under ``/api/experimental/<group>/...`` in a
group identified as ``server.experimental``, carry no compatibility guarantees,
and keep their plain endpoint identifier (``session.stats`` stays
``session.stats`` even though it is served from
``/api/experimental/session/stats``).
"""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter

from cscode.core.config import ConfigStore, load_config
from cscode.core.flag import FlagStates, states_for
from cscode.schema.flags import UI_FLAGS
from cscode.server.state import state

EXPERIMENTAL_DESCRIPTION: Final = "Experimental: without compatibility guarantees."

experimental_router = APIRouter(prefix="/api/experimental", tags=["experimental"])


async def _current_flag_states() -> FlagStates:
    """Flags for the merged config (files, saved config, environment), read per request."""
    saved = await ConfigStore(state.db).get() if state.db is not None else None
    return states_for(load_config(db_config=saved))


@experimental_router.get(
    "/flag",
    description=f"Resolved feature flags clients may act on, keyed by flag name. {EXPERIMENTAL_DESCRIPTION}",
)
async def feature_flags() -> dict[str, bool]:
    # OpenCode returns a bare record limited to the UI-facing flags (no data envelope).
    flags = await _current_flag_states()
    return {key: flags[key].enabled for key in UI_FLAGS}


@experimental_router.get("/ping", description=f"Health probe for the experimental surface. {EXPERIMENTAL_DESCRIPTION}")
async def ping() -> dict[str, bool]:
    return {"pong": True, "experimental": True}
