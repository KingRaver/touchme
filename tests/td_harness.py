"""Call td-mcp tools through a real stdio server, one process per call."""

import asyncio
import base64
import io
import os
import sys
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from PIL import Image


class Refused(Exception):
    pass


def _client() -> Client:
    return Client(
        StdioTransport(command=sys.executable, args=["-m", "td_mcp.server"], env=dict(os.environ))
    )


class Td:
    def __init__(self, read_only: bool = False) -> None:
        """With `read_only`, a tool not annotated read-only cannot be called."""
        self.allowed: set[str] | None = None
        if read_only:

            async def names() -> set[str]:
                async with _client() as client:
                    return {
                        tool.name
                        for tool in await client.list_tools()
                        if tool.annotations is not None and tool.annotations.read_only_hint
                    }

            self.allowed = asyncio.run(names())

    def _call(self, tool: str, args: dict[str, Any]) -> Any:
        if self.allowed is not None and tool not in self.allowed:
            raise AssertionError(f"{tool} is not read-only")

        async def run():
            async with _client() as client:
                return await client.call_tool(tool, args, raise_on_error=False)

        result = asyncio.run(run())
        if result.is_error:
            raise Refused(str(getattr(result.content[0], "text", result.content[0])))
        return result

    def __call__(self, tool: str, **args: Any) -> dict[str, Any]:
        result = self._call(tool, args)
        assert result.structured_content is not None
        return result.structured_content

    def image(self, path: str) -> Image.Image:
        content = self._call("td_capture_top", {"path": path}).content[0]
        return Image.open(io.BytesIO(base64.b64decode(content.data))).convert("RGB")
