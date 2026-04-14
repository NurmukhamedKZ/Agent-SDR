from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport, StdioTransport
import asyncio

# async def main():
#     # Подключение к удалённому серверу
#     transport = StreamableHttpTransport("http://localhost:8000/mcp")
    
#     async with Client(transport) as client:
#         # Список доступных tools
#         tools = await client.list_tools()
#         for tool in tools:
#             print(tool.name)
        
#         # Вызов tool
#         result = await client.call_tool(
#             "web_search",
#             {"query": "B2C startups in Kazakhstan", "count": 3}
#         )
        
#         print(result.content[0].text)

# asyncio.run(main())

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import asyncio

from langchain_mcp_adapters.tools import load_mcp_tools
from langchain.agents import create_agent

async def main():
    async with streamable_http_client(url="http://localhost:8000/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await load_mcp_tools(session)

            agent = create_agent("gpt-4.1", tools)

            response = await agent.ainvoke({
                "messages": "найди B2C стартапы в Казахстане"
            })
            print(response)

asyncio.run(main())