import asyncio, os, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentmem.server"],
        env={**os.environ, "AGENTMEM_ROOT": os.path.expanduser("~/test-project")},
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            print("tools:", [t.name for t in (await s.list_tools()).tools])
            res = await s.call_tool("get_overview", {})
            print(res.content[0].text[:1500])

asyncio.run(main())
