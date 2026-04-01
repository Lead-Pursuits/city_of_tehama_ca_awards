from unittest.mock import AsyncMock
import asyncio

async def test():
    m = AsyncMock(return_value="foo")
    result = await m
    print(f"Result: {result}")

if __name__ == "__main__":
    asyncio.run(test())
