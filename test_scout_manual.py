import asyncio
from dotenv import load_dotenv
load_dotenv()

from app.graph.pipeline import SDRState
from app.agents.scout import scout_node

async def main():
    state: SDRState = {
        "customer_id": "test-001",
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }
    result = await scout_node(state)
    print(f"\nLeads found: {len(result['leads'])}")
    for lead in result['leads']:
        print(f"  - {lead.company_name} ({lead.telegram_handle})")
    if result['errors']:
        print(f"\nErrors: {result['errors']}")

asyncio.run(main())
