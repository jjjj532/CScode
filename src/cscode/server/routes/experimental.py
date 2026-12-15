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

EXPERIMENTAL_DESCRIPTION: Final = "Experimental: without compatibility guarantees."

experimental_router = APIRouter(prefix="/api/experimental", tags=["experimental"])


@experimental_router.get("/ping", description=f"Health probe for the experimental surface. {EXPERIMENTAL_DESCRIPTION}")
async def ping() -> dict[str, bool]:
    return {"pong": True, "experimental": True}
