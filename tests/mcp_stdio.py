"""Run against the isolated HTTP server from browser.sh."""

import asyncio
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "ambient", "mcp"],
        env={"XDG_DATA_HOME": os.environ["XDG_DATA_HOME"]},
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        assert len((await client.list_tools()).tools) == 11
        result = await client.call_tool("get_transcript", {"session": 1})
        assert not result.isError and "SUPERPRO" in str(result.content)


if __name__ == "__main__":
    asyncio.run(check())
