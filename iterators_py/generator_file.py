from dataclasses import dataclass
from typing import Iterator, TextIO
import csv


@dataclass(frozen=True)
class Trade:
    trade_id: int
    timestamp: int
    symbol: str
    price: float
    qty: int


def iter_trades(file: TextIO) -> Iterator[Trade]:
    reader = csv.DictReader(file)

    for row in reader:
        yield Trade(
            trade_id=int(row["trade_id"]),
            timestamp=int(row["timestamp"]),
            symbol=row["symbol"],
            price=float(row["price"]),
            qty=int(row["qty"]),
        )


with open("/Users/anubhav100rao/development/python_quant/iterators_py/trades.csv", newline="") as f:
    for trade in iter_trades(f):
        print(trade)
