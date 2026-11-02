"""一个最小的 MCP 服务器（stdio），用来验证「外部服务器工具接入」这条链路。

只提供两个只读工具：echo（回显）和 now（当前时间）。
"""
import asyncio
from datetime import datetime

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

app = Server("demo-mcp")


@app.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(name="echo", description="回显你给的文本",
             inputSchema={"type": "object", "properties": {"text": {"type": "string"}},
                          "required": ["text"]}),
        Tool(name="now", description="返回当前时间",
             inputSchema={"type": "object", "properties": {}}),
    ]


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    if name == "echo":
        return [TextContent(type="text", text=f"echo: {arguments.get('text', '')}")]
    return [TextContent(type="text", text=datetime.now().isoformat(timespec="seconds"))]


async def main() -> None:
    async with stdio_server() as (read, write):
        await app.run(read, write, app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
