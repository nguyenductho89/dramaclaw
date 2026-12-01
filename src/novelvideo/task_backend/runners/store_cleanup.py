"""Closing project stores at the end of a task."""

from __future__ import annotations

import logging
from typing import Any


async def close_quietly(store: Any) -> None:
    """Close a store without letting a failure mask the task result.

    A store owns an aiosqlite worker thread. Left open it outlives the task's
    event loop and ends in "Event loop is closed".
    """
    close = getattr(store, "close", None)
    if close is None:
        return
    try:
        await close()
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("Closing store failed", exc_info=True)
