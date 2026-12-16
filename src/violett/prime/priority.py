"""Cooperative priority for local inference sharing one host event loop."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager


class InferenceSlots:
    """One local generation at a time. A foreground waiter cancels a research generation."""

    def __init__(self) -> None:
        self._slot = asyncio.Lock()
        self._research: asyncio.Task[object] | None = None
        self._foreground = 0

    @asynccontextmanager
    async def claim(self, *, research: bool = False) -> AsyncGenerator[None, None]:
        if research and self._foreground:
            raise BlockingIOError("PRIME is using inference")
        if not research:
            self._foreground += 1
            if self._research and not self._research.cancelling():
                self._research.cancel()
        try:
            async with self._slot:
                if research:
                    if self._foreground:
                        raise BlockingIOError("PRIME is waiting")
                    self._research = asyncio.current_task()
                try:
                    yield
                finally:
                    if research:
                        self._research = None
        finally:
            if not research:
                self._foreground -= 1

    @property
    def foreground_busy(self) -> bool:
        return self._foreground > 0

    @property
    def research_busy(self) -> bool:
        return self._research is not None
