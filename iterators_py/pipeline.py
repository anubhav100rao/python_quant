import os
from dataclasses import dataclass
from typing import Iterable, Iterator, TextIO
import csv


@dataclass(frozen=True)
class Trade:
    timestamp: int
    symbol: str
    price: float
    qty: int


@dataclass(frozen=True)
class TradeValue:
    symbol: str
    notional: float


def extract_rows(file: TextIO) -> Iterator[dict[str, str]]:
    reader = csv.DictReader(file)
    for row in reader:
        yield row


def parse_trades(rows: Iterable[dict[str, str]]) -> Iterator[Trade]:
    for row in rows:
        yield Trade(
            timestamp=int(row["timestamp"]),
            symbol=row["symbol"],
            price=float(row["price"]),
            qty=int(row["qty"]),
        )


def valid_trades(trades: Iterable[Trade]) -> Iterator[Trade]:
    for trade in trades:
        if trade.price > 0 and trade.qty > 0:
            yield trade


def to_trade_values(trades: Iterable[Trade]) -> Iterator[TradeValue]:
    for trade in trades:
        yield TradeValue(
            symbol=trade.symbol,
            notional=trade.price * trade.qty,
        )


def write_values(values: Iterable[TradeValue], file: TextIO) -> None:
    writer = csv.DictWriter(file, fieldnames=["symbol", "notional"])
    writer.writeheader()

    for value in values:
        writer.writerow({
            "symbol": value.symbol,
            "notional": value.notional,
        })


def run_pipeline(input_path: str, output_path: str) -> None:
    with open(input_path, newline="") as inp, open(output_path, "w", newline="") as out:
        rows = extract_rows(inp)  # rows is agenerator object
        trades = parse_trades(rows)  # trades is a generator object
        trades = valid_trades(trades)
        values = to_trade_values(trades)  # values is a generator object
        write_values(values, out)


# --- DRIVER CODE ---
if __name__ == "__main__":
    # 1. Define filenames
    input_file = "/Users/anubhav100rao/development/python_quant/iterators_py/input_trades.csv"
    output_file = "/Users/anubhav100rao/development/python_quant/iterators_py/output_values.csv"

    # 2. Create a dummy input CSV with test scenarios
    print("Creating dummy dataset...")
    with open(input_file, "w") as f:
        f.write("timestamp,symbol,price,qty\n")
        f.write("1672531200,AAPL,150.50,10\n")  # Valid: Notional = 1505.0
        # Invalid: Negative price (will be dropped)
        f.write("1672531201,TSLA,-50.00,5\n")
        # Invalid: Zero qty (will be dropped)
        f.write("1672531202,MSFT,250.00,0\n")
        f.write("1672531203,GOOG,100.00,20\n")  # Valid: Notional = 2000.0

    # 3. Run your pipeline
    print("Running pipeline...")
    run_pipeline(input_file, output_file)

    # 4. Read and print the output to verify
    print("\n--- Pipeline Output ---")
    with open(output_file, "r") as f:
        print(f.read())
    print("-----------------------\n")

    # 5. Cleanup the generated files (optional)
    os.remove(input_file)
    os.remove(output_file)
    print("Cleanup complete.")
