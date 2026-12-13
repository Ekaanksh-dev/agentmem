import asyncio, os
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(
        command=".venv/bin/python",
        args=["-m", "agentmem.server"],
        env={**os.environ, "PYTHONPATH": "src", "AGENTMEM_ROOT": os.path.expanduser("~/test-project")},
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            listed = await s.list_tools()
            print("tools:", [t.name for t in listed.tools])
            res = await s.call_tool("get_overview", {})
            print(res.content[0].text)

asyncio.run(main())
