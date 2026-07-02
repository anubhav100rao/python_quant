from dataclasses import dataclass
import time
import httpx
import asyncio


def expensive_black_scholes(option):
    time.sleep(2)


# bad example
async def price_options(options):
    for option in options:
        option.price = expensive_black_scholes(option)

# better will be to use mutliprocessing, native extensions, Numpy, Rust/C++, or process pool


# good use case
async def fetch_all_symbols(symbols):
    async with httpx.AsyncClient() as client:
        tasks = [client.get(f"https://api/prices/{s}") for s in symbols]
        return await asyncio.gather(*tasks)
"""
What does await means ?
await cannot continue until this I/O finishes.
Event loop, please run something else meanwhile.
"""


# example on coroutines
async def fetch_price(symbol: str) -> float:
    return 100.0


async def exec_fetch_price1():
    coro = fetch_price()  # coroutine object

    price = await coro  # actually runs it
    return price


def exec_fetch_price_bad_example(symbols):
    # this will only print coroutine objects
    prices = [fetch_price(s) for s in symbols]
    print(prices)


async def exec_fetch_price_good_example(symbols):
    return await asyncio.gather(*(fetch_price(s) for s in symbols))


async def fetch(url):
    time.sleep(2)


async def sequential_fetch():
    a = await fetch("A")
    b = await fetch("B")
    c = await fetch("C")
    return [a, b, c]


async def concurrent_fetch():
    results = await asyncio.gather(
        fetch("A"),
        fetch("B"),
        fetch("C")
    )
    return results


async def fetch_with_timeout(symbol: str) -> float:
    async with httpx.AsyncClient(timeout=1.0) as client:
        response = await client.get(symbol)
        return response


@dataclass(frozen=True)
class Price:
    symbol: str
    bid: float
    ask: float


class MarketDataClient:
    def __init__(self, base_url: str, timeout: float = 1.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=self.timeout)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        assert self._client is not None
        await self._client.aclose()

    async def get_price(self, symbol: str) -> Price:
        assert self._client is not None

        response = await self._client.get(f"{self.base_url}/prices/{symbol}")
        response.raise_for_status()

        data = response.json()
        return Price(
            symbol=symbol,
            bid=float(data["bid"]),
            ask=float(data["ask"]),
        )


async def exec_market_data_client():
    async with MarketDataClient("https://example.com") as client:
        price = await client.get_price("BTC-USD")
        print(price)

"""
Async is for I/O concurrency, not CPU parallelism.

Never block the event loop.

Use one shared HTTP async client or DB pool.

Always bound concurrency.

Always set timeouts.

Retries need backoff, jitter, attempt limits, and idempotency checks.

Use Queue(maxsize=N) for producer-consumer backpressure.

Use Semaphore for max in-flight work.

Use rate limiter for requests/sec.

Use Pydantic for validating external input/output.

Use one DB session per request/unit of work, not one global shared mutable session.

Think about partial failure, ordering, cancellation, and graceful shutdown.

In codebase rounds, clean integration matters more than fancy abstractions.

"""
